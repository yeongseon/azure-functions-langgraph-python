"""Transport-neutral request-to-execution planning helpers (#861).

The classic ``HttpRequest``/``HttpResponse`` adapter (``_handlers.py``) and the
FastAPI true-streaming adapter (``streaming.py``) previously carried byte-for-byte
copies of the thread-id, version-negotiation, configuration and optional-model
rules. Those rules live here once, free of any transport types, so a new route
surface cannot drift from them. Each adapter keeps its own request decoding,
error-response encoding, locking lifecycle and result delivery.

Everything here is private; nothing is exported from the package.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import functools
import inspect
import logging
from typing import Any, NamedTuple, TypeVar, cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.message import add_messages
from langgraph.pregel import Pregel
from langgraph.types import Command
from pydantic import JsonValue

from azure_functions_langgraph._endpoint import _is_model_type
from azure_functions_langgraph._native_json import NativeJsonInvokeRequest
from azure_functions_langgraph._stream_options import (
    prepare_stream_kwargs as prepare_stream_kwargs,
)
from azure_functions_langgraph._stream_options import (
    unwrap_upstream_binding,
)
from azure_functions_langgraph._validation import (
    ValidationErrorDetail,
    validate_input_messages,
    validate_input_structure,
    validate_native_config,
    validate_thread_id,
)
from azure_functions_langgraph.contracts import InvokeRequest
from azure_functions_langgraph.observability import (
    RunContext,
    RunObserver,
    finish_context,
    safe_observer_call,
)

logger = logging.getLogger(__name__)

VERSION_UNSUPPORTED_STATUS = 422
LOCK_ACQUIRE_FAILED_DETAIL = "Thread lock could not be acquired"


def report_lock_acquire_failure(
    observer: RunObserver,
    ctx: RunContext,
    graph_name: str,
    exc: Exception,
    *,
    redact_errors: bool = False,
) -> None:
    """Log a raising lock backend and report a started-then-failed run to the observer."""
    error = RuntimeError(LOCK_ACQUIRE_FAILED_DETAIL) if redact_errors else exc
    logger.error(
        "Graph %s thread lock acquisition failed",
        graph_name,
        exc_info=(type(error), error, error.__traceback__),
    )
    safe_observer_call(observer, "on_run_started", ctx, redact_errors=redact_errors)
    safe_observer_call(
        observer, "on_run_failed", finish_context(ctx), error, redact_errors=redact_errors
    )


def decode_invoke_input(
    request: InvokeRequest | NativeJsonInvokeRequest,
) -> JsonValue | dict[str, Any] | Command[Any]:
    if request.command is not None:
        return Command(resume=request.command.resume)
    if isinstance(request, InvokeRequest) and request.input is None:
        message = "Validated invoke request is missing input"
        raise RuntimeError(message)
    return request.input


class RunPlan(NamedTuple):
    """Admission outcome for a run's execution config.

    ``config`` is the client-supplied config (``{}`` when absent), ``thread_id``
    the validated thread identity (or ``None``) and ``error`` a 400-class message
    when admission failed (in which case ``thread_id`` is ``None``).
    """

    config: dict[str, Any]
    thread_id: str | None
    error: str | None


def has_checkpointer(graph: Any) -> bool:
    """Whether a graph has a checkpointer attached (the ``checkpointer`` is not ``None``).

    Every surface asks this the same way: for the observer context's
    ``has_checkpointer`` field, and to decide whether a thread identity needs the
    ``ThreadLock``. A LangGraph ``True``/``False`` sentinel counts as attached;
    the lock-scope helper separately ignores those sentinels.
    """
    return getattr(graph, "checkpointer", None) is not None


def extract_thread_id(config: dict[str, Any]) -> tuple[str | None, str | None]:
    """Extract ``thread_id`` from *config*, returning ``(thread_id, error_message)``.

    Returns ``(None, None)`` when ``configurable`` is absent or has no thread_id.
    Returns ``(None, error)`` when ``configurable`` or ``thread_id`` is malformed.
    """
    configurable = config.get("configurable")
    if configurable is None:
        return None, None
    if not isinstance(configurable, dict):
        return None, "config.configurable must be an object"
    thread_id = configurable.get("thread_id")
    if thread_id is None:
        return None, None
    if not isinstance(thread_id, str):
        return None, "config.configurable.thread_id must be a string"
    tid_err = validate_thread_id(thread_id)
    if tid_err:
        return None, tid_err
    return thread_id, None


def require_checkpoint_thread_id(checkpointer: Any, thread_id: str | None) -> str | None:
    """Return an error message if a checkpointed graph is run without a thread."""
    if isinstance(checkpointer, BaseCheckpointSaver) and thread_id is None:
        return "config.configurable.thread_id is required for checkpointed graphs"
    return None


def validated_run_thread(
    config: dict[str, Any], checkpointer: Any
) -> tuple[str | None, str | None]:
    """Validate the thread identity of a run against the graph's checkpointer."""
    thread_id, error = extract_thread_id(config)
    if error:
        return None, error
    return thread_id, require_checkpoint_thread_id(checkpointer, thread_id)


def plan_run_config(request_config: dict[str, Any] | None, graph: Any) -> RunPlan:
    """Build the execution config and thread identity for a native run.

    Client config structure/policy admission has already happened at parse time;
    this step only derives the thread identity and enforces the checkpointer rule.
    """
    config = request_config or {}
    thread_id, error = validated_run_thread(config, getattr(graph, "checkpointer", None))
    if error:
        return RunPlan(config, None, error)
    return RunPlan(config, thread_id, None)


def method_accepts_kwarg(method: Any, name: str) -> bool:
    """Return ``True`` if *method* accepts a keyword argument called *name*.

    Matches an explicit parameter named *name* or a ``**kwargs`` catch-all;
    returns ``False`` when the signature cannot be introspected (e.g. some
    C-level callables). Native/Streaming use it for ``version`` and Platform
    for ``context``; only the probe is shared, each surface keeps its own
    request field, status/message and forwarding rule.
    """
    try:
        sig = inspect.signature(method)
    except Exception:
        return False
    for param in sig.parameters.values():
        if param.name == name or param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _legacy_langgraph_method(method: Any) -> bool:
    """Identify upstream Pregel methods predating the explicit output-version API."""
    if not inspect.ismethod(method):
        return False
    if method.__name__ not in ("invoke", "ainvoke", "stream", "astream"):
        return False
    # Check the actual implementation, not the graph's class or package version.
    # Custom graph overrides and legitimate **kwargs wrappers keep their contract.
    if method.__func__ is not getattr(Pregel, method.__name__, None):
        return False
    try:
        return "version" not in inspect.signature(method).parameters
    except (TypeError, ValueError):
        return False


def method_accepts_version(method: Any) -> bool:
    """Check version forwarding without mistaking legacy Pregel kwargs for support."""
    return method_accepts_kwarg(method, "version") and not _legacy_langgraph_method(method)


def negotiate_version(
    method: Any, version: str | None, graph_name: str
) -> tuple[dict[str, str], str | None]:
    """Resolve a caller's ``version`` into ``(forwardable_kwargs, error_message)``.

    ``({}, None)`` when no version was requested or v1 is already the default
    on an identified legacy upstream method, ``({"version": v}, None)`` when
    it can be forwarded, or ``({}, message)`` (a 422 for the adapter) otherwise.
    Structural custom graphs keep their existing keyword-forwarding contract.
    """
    if version is None:
        return {}, None
    method, _ = unwrap_upstream_binding(method)
    if version == "v1" and _legacy_langgraph_method(method):
        return {}, None
    if not method_accepts_version(method):
        return {}, (
            f"Graph {graph_name!r} does not accept a 'version' argument (requires langgraph>=1.1)"
        )
    return {"version": version}, None


def validate_optional_model(model: type[Any] | None, label: str) -> None:
    """Reject a non-``BaseModel`` *model* early, unless it is ``None``.

    ``request_model``/``response_model`` are wrapped in the transport envelope
    for metadata generation (issue #349), and the wrapper silently falls back to
    the generic envelope for non-model inputs. Validating at ``register()`` keeps
    the failure fast and close to the caller.
    """
    if model is not None and not _is_model_type(model):
        raise TypeError(f"{label} must be a Pydantic BaseModel subclass, got {model!r}")


class Rejection(NamedTuple):
    """A pre-execution rejection: HTTP status plus client-safe detail."""

    status: int
    detail: str | list[ValidationErrorDetail]


_AuthorizationT = TypeVar("_AuthorizationT")


def method_accepts_context(method: Any) -> bool:
    """Require an explicit context keyword; a catch-all may silently discard it."""
    try:
        signature = inspect.signature(method, follow_wrapped=False)
        parameter = signature.parameters.get("context")
        signature.bind_partial(None, context=None)
    except Exception:
        return False
    return parameter is not None and parameter.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    )


def _consume_future(future: asyncio.Future[Any]) -> None:
    if not future.cancelled():
        future.exception()


def _cancel_future(future: asyncio.Future[Any]) -> None:
    future.cancel()
    future.add_done_callback(_consume_future)


def _dispose_future(future: asyncio.Future[Any]) -> None:
    if future.done():
        _consume_future(future)
    else:
        loop = future.get_loop()
        if loop.is_running():
            loop.call_soon_threadsafe(_cancel_future, future)
        else:
            _cancel_future(future)


def safe_execution_error(
    error: BaseException, kwargs: dict[str, Any], *, resume: bool = False
) -> BaseException:
    """Do not hand context-bearing upstream exceptions or tracebacks to telemetry."""
    if "context" in kwargs or resume:
        if isinstance(error, asyncio.CancelledError):
            return asyncio.CancelledError()
        if isinstance(error, GeneratorExit):
            return GeneratorExit()
        return RuntimeError(
            "Graph execution failed during interrupt resume"
            if resume
            else "Graph execution failed with server-owned runtime context"
        )
    return error


def prepare_context(
    method: Any,
    factory: Callable[[_AuthorizationT], object] | None,
    authorization: _AuthorizationT,
) -> dict[str, Any] | Rejection:
    """Resolve server-owned context once, without driving an async runtime."""
    if factory is None:
        return {}
    if not method_accepts_context(method):
        return Rejection(422, "Selected graph method does not support runtime context")
    try:
        if inspect.iscoroutinefunction(factory) or inspect.iscoroutinefunction(
            getattr(factory, "__call__", None)
        ):
            return Rejection(500, "Runtime context factory must be synchronous on this route")
        context = factory(authorization)
        if inspect.isawaitable(context):
            if inspect.iscoroutine(context) or inspect.isgenerator(context):
                context.close()
            elif isinstance(context, asyncio.Future):
                _dispose_future(context)
            return Rejection(500, "Runtime context factory must be synchronous on this route")
    except asyncio.CancelledError:
        raise asyncio.CancelledError from None
    except Exception:
        # This callback boundary must never log/retain application exception secrets.
        return Rejection(500, "Runtime context factory failed")
    return {"context": context}


async def prepare_context_async(
    method: Any,
    factory: Callable[[_AuthorizationT], object] | None,
    authorization: _AuthorizationT,
) -> dict[str, Any] | Rejection:
    """Resolve/await once before locks; cancellation is not a factory error."""
    if factory is None:
        return {}
    if not method_accepts_context(method):
        return Rejection(422, "Selected graph method does not support runtime context")
    try:
        result = factory(authorization)
        if (
            isinstance(result, asyncio.Future)
            and not result.done()
            and result.get_loop() is not asyncio.get_running_loop()
        ):
            _dispose_future(result)
            return Rejection(500, "Runtime context factory failed")
        context = await result if inspect.isawaitable(result) else result
    except asyncio.CancelledError:
        raise asyncio.CancelledError from None
    except Exception:
        return Rejection(500, "Runtime context factory failed")
    return {"context": context}


# ``add_messages(format=...)`` binds its keyword options onto the undecorated reducer with
# ``functools.partial``; that function is only reachable through such a partial.
_ADD_MESSAGES_FUNC = cast(Any, add_messages)(format="langchain-openai").func


def uses_add_messages(graph: Any) -> bool:
    """Whether *graph*'s ``messages`` channel reduces with LangGraph's ``add_messages``.

    Proven from the compiled graph's channel, never inferred from the key name: the exact
    ``add_messages`` or its keyword-configured form ``add_messages(format=...)``. Protocol-only
    graphs and graphs with their own ``messages`` semantics are not preflighted.
    """
    channels = getattr(graph, "channels", None)
    channel = channels.get("messages") if isinstance(channels, Mapping) else None
    operator = getattr(channel, "operator", None)
    if operator is add_messages:
        return True
    return (
        isinstance(operator, functools.partial)
        and operator.func is _ADD_MESSAGES_FUNC
        and not operator.args
    )


def admit_request_structure(
    request: Any,
    *,
    max_depth: int,
    max_nodes: int,
    allowed_configurable_keys: frozenset[str],
    graph: Any = None,
) -> Rejection | None:
    """Admit a validated invoke/stream model's ``input`` and ``config`` payloads.

    Enforces structural depth/size limits on both payloads, the native
    config policy (only approved ``config.configurable`` keys) and that
    ``input.messages`` entries are coercible to messages when the graph reduces that channel with
    ``add_messages``. Returns a
    ``Rejection`` (400, or a sanitized 422 for malformed messages) or ``None``
    when the request is admissible.
    """
    structure_err = validate_input_structure(
        request.command.resume
        if isinstance(request, (InvokeRequest, NativeJsonInvokeRequest))
        and request.command is not None
        else request.input,
        max_depth=max_depth,
        max_nodes=max_nodes,
    )
    if structure_err:
        return Rejection(400, structure_err)
    if request.config:
        config_err = validate_input_structure(
            request.config, max_depth=max_depth, max_nodes=max_nodes
        )
        if config_err:
            return Rejection(400, config_err)
        policy_err = validate_native_config(request.config, allowed_configurable_keys)
        if policy_err:
            return Rejection(400, policy_err)
    if uses_add_messages(graph) and (message_errors := validate_input_messages(request.input)):
        return Rejection(422, message_errors)
    return None
