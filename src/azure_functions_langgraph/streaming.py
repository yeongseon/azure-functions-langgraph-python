"""StreamingLangGraphApp — opt-in **true** HTTP/SSE streaming for LangGraph graphs.

Unlike :class:`~azure_functions_langgraph.app.LangGraphApp`, whose ``/stream``
endpoint returns **buffered** SSE (all chunks collected, then flushed after the
run completes), this app serves ``/stream`` as a real, incrementally-flushed
``text/event-stream`` response: each event LangGraph emits is written to the
wire as soon as it is produced.

This is a deliberately **separate** app type. Azure Functions Python v2 exposes
true HTTP streaming only through the ``azurefunctions-extensions-http-fastapi``
extension (runtime 4.34.1+), which switches the **entire** function app to the
FastAPI/ASGI request/response model. That model cannot be mixed with the classic
``azure.functions.HttpRequest``/``HttpResponse`` routes ``LangGraphApp`` is built
on, so the classic app keeps its buffered contract untouched and callers opt in
to true streaming by constructing :class:`StreamingLangGraphApp` instead (issue
#406).

Runtime prerequisites (a real deploy must satisfy all three):

- Azure Functions runtime **4.34.1+**.
- The ``streaming`` extra installed (``pip install
  azure-functions-langgraph[streaming]``) so the FastAPI extension is present.
- ``PYTHON_ENABLE_INIT_INDEXING=1`` in the Function App settings.
- On Linux Consumption with Python 3.12 or earlier,
  ``PYTHON_ISOLATE_WORKER_DEPENDENCIES=1`` in the Function App settings.

Because enabling HTTP streaming makes the whole app FastAPI-based, **every**
route here (health, invoke, stream) returns an extension response type; there is
no classic-route fallback within a ``StreamingLangGraphApp``.

Scope note: thread-state retrieval
(``GET /graphs/{name}/threads/{thread_id}/state``) is intentionally **not**
exposed on the streaming surface. Use the classic :class:`LangGraphApp` for
state inspection; the streaming app is focused on invoke + true-streaming
delivery.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Collection, Iterable, Sequence
import dataclasses
from dataclasses import dataclass, field
import json
import logging
import os
from typing import Any
import warnings

import azure.functions as func
from langchain_core.messages import BaseMessage
from langgraph.types import Command
from pydantic import BaseModel, JsonValue, ValidationError

from azure_functions_langgraph._execution_plan import (
    LOCK_ACQUIRE_FAILED_DETAIL,
    VERSION_UNSUPPORTED_STATUS,
    Rejection,
    admit_request_structure,
    decode_invoke_input,
    has_checkpointer,
    negotiate_version,
    plan_run_config,
    prepare_context_async,
    prepare_stream_kwargs,
    report_lock_acquire_failure,
    safe_execution_error,
    validate_optional_model,
)
from azure_functions_langgraph._handlers import _serialize_graph_output
from azure_functions_langgraph._json import (
    dumps,
    dumps_native_invoke,
    dumps_native_stream,
    encode_interrupts,
)
from azure_functions_langgraph._native_json import NativeJsonInvokeRequest, NativeJsonStreamRequest
from azure_functions_langgraph._topology import (
    build_topology_plan,
    check_declared_lock_backend,
    enforce_topology,
)
from azure_functions_langgraph._validation import (
    ValidationErrorDetail,
    sanitized_validation_errors,
    snapshot_allowed_configurable_keys,
    validate_body_size,
    validate_graph_name,
)
from azure_functions_langgraph.authorization import AuthorizationAction
from azure_functions_langgraph.contracts import (
    HealthResponse,
    HealthStatus,
    InvokeRequest,
    InvokeResponse,
    StreamRequest,
)
from azure_functions_langgraph.locks import InProcessThreadLock, ThreadLock
from azure_functions_langgraph.locks._async import (
    acquire_thread_lock,
    async_thread_lock,
    release_thread_lock,
    run_sync_retaining_ownership,
)
from azure_functions_langgraph.locks._scope import graph_lock_scope, scope_thread_lock
from azure_functions_langgraph.locks.guard import (
    OwnershipGuard,
    check_ownership_guard,
    guard_run_config,
)
from azure_functions_langgraph.observability import (
    NoOpRunObserver,
    RunContext,
    RunObserver,
    RunRejectedReason,
    finish_context,
    new_run_context,
    request_id_from_headers,
    safe_observer_call,
)
from azure_functions_langgraph.protocols import (
    AsyncInvocableGraph,
    AsyncStreamableGraph,
    InvocableGraph,
    StreamableGraph,
)
from azure_functions_langgraph.streaming_authorization import (
    StreamingAuthorizationContext,
    StreamingThreadAuthorizer,
    _authorization_status,
)

logger = logging.getLogger(__name__)

# Route path templates — kept identical to the native LangGraphApp surface so a
# streaming deployment answers the same URLs (minus the state endpoint).
_ROUTE_HEALTH = "health"
_ROUTE_HEALTH_DETAILS = "health/details"
_ROUTE_INVOKE = "graphs/{name}/invoke"
_ROUTE_STREAM = "graphs/{name}/stream"

# Friendly install hint surfaced when the FastAPI extension is missing.
_EXTRA_HINT = (
    "StreamingLangGraphApp requires the optional 'streaming' extra "
    "(the azurefunctions-extensions-http-fastapi extension). Install it with: "
    "pip install azure-functions-langgraph[streaming]"
)


def _import_fastapi_extension() -> Any:
    """Import the FastAPI extension response/request types, or raise a hint.

    Kept lazy (not a module-level import) so ``import
    azure_functions_langgraph.streaming`` stays cheap and the class can be
    referenced for typing/metadata even when the ``streaming`` extra is not
    installed. The friendly :class:`ImportError` names the extra to install.
    """
    try:
        from azurefunctions.extensions.http import fastapi as ext
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise ImportError(_EXTRA_HINT) from exc
    return ext


# ------------------------------------------------------------------
# Registration record
# ------------------------------------------------------------------


@dataclass
class _StreamRegistration:
    """Internal registration record for a compiled graph on the streaming app."""

    graph: Any
    name: str
    description: str | None = None
    stream_enabled: bool = True
    async_mode: bool = False
    auth_level: func.AuthLevel | None = None
    request_model: type[Any] | None = None
    response_model: type[Any] | None = None
    allowed_configurable_keys: frozenset[str] = frozenset()
    native_json: bool = False
    context_factory: Callable[[StreamingAuthorizationContext], object] | None = field(
        default=None, repr=False
    )


# ------------------------------------------------------------------
# Request parsing helpers (Starlette Request → validated contract model)
# ------------------------------------------------------------------


async def _read_json_body(req: Any, *, max_request_body_bytes: int) -> Any:
    """Read and JSON-decode a Starlette request body, enforcing the size cap.

    Returns the decoded JSON object on success, or a ``_JsonError`` sentinel
    carrying the ``(status_code, detail)`` to translate into a JSON response.
    """
    # Reject a declared oversize body before reading anything. Actual bytes
    # are still checked below, so a missing or misleading header cannot
    # smuggle an oversize body past the cap.
    headers = getattr(req, "headers", {}) or {}
    declared = headers.get("content-length") or headers.get("Content-Length")
    if declared is not None:
        try:
            declared_bytes = int(declared)
        except (TypeError, ValueError):
            declared_bytes = -1
        if declared_bytes > max_request_body_bytes:
            return _JsonError(413, f"Request body too large (max {max_request_body_bytes} bytes)")
    stream = getattr(req, "stream", None)
    if callable(stream):
        chunks: list[bytes] = []
        total = 0
        rejected = False
        iterator = stream()
        async for chunk in iterator:
            chunk_bytes = bytes(chunk)
            if total + len(chunk_bytes) > max_request_body_bytes:
                # Abort before appending the over-limit chunk, so buffered
                # memory stays within the cap.
                rejected = True
                break
            chunks.append(chunk_bytes)
            total += len(chunk_bytes)
        if rejected:
            aclose = getattr(iterator, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()
                except Exception as exc:
                    logger.error(
                        "Request body stream cleanup failed (%s)",
                        type(exc).__name__,
                    )
            return _JsonError(413, f"Request body too large (max {max_request_body_bytes} bytes)")
        raw_body = b"".join(chunks)
    else:
        # Fallback for request doubles that only expose body().
        raw_body = await req.body()
        size_err = validate_body_size(raw_body, max_request_body_bytes)
        if size_err:
            return _JsonError(413, size_err)
    try:
        return json.loads(raw_body) if raw_body else {}
    except (ValueError, RecursionError):
        return _JsonError(400, "Invalid JSON body")


@dataclass(frozen=True)
class _JsonError:
    """Internal marker for a pre-execution failure to render as a JSON error."""

    status_code: int
    detail: str | list[ValidationErrorDetail]


def _validate_request(
    body: Any,
    model: type[Any],
    *,
    max_input_depth: int,
    max_input_nodes: int,
    allowed_configurable_keys: frozenset[str] = frozenset(),
    has_checkpointer: bool = True,
    graph: Any = None,
) -> Any:
    """Validate a decoded body against *model* and its input/config structure.

    Returns the validated model instance, or a ``_JsonError`` on failure.
    """
    if issubclass(model, (InvokeRequest, NativeJsonInvokeRequest)):
        from azure_functions_langgraph._validation import validate_resume_structure

        if error := validate_resume_structure(
            body, max_depth=max_input_depth, max_nodes=max_input_nodes
        ):
            return _JsonError(400, error)
    try:
        request = model.model_validate(body, context={"has_checkpointer": has_checkpointer})
    except ValidationError as exc:
        details = sanitized_validation_errors(
            exc, redact_command=issubclass(model, (InvokeRequest, NativeJsonInvokeRequest))
        )
        logger.debug("Streaming request validation failed: %s", details)
        return _JsonError(422, details)
    rejection = admit_request_structure(
        request,
        max_depth=max_input_depth,
        max_nodes=max_input_nodes,
        allowed_configurable_keys=allowed_configurable_keys,
        graph=graph,
    )
    if rejection is not None:
        return _JsonError(rejection.status, rejection.detail)
    return request


def _inspect_default(value: Any) -> Any:
    """Expose every container Pydantic's JSON dump expands to the finite check.

    Pydantic expands any sized collection (set, frozenset, deque, ...), while the shared fallback
    would stringify it before finiteness is checked. One-shot iterators (generators, iterators,
    ``map``) are NOT inspected because consuming them would change the output; Pydantic expands
    them during final encoding, so a non-finite value inside one is still rewritten to ``null``
    (known limit; LangGraph state normally holds materialized values). Other values defer to the
    shared fallback.
    """
    if isinstance(value, Collection) and not isinstance(
        value, (str, bytes, bytearray, BaseModel, BaseMessage)
    ):
        return list(value)
    return json.loads(dumps(value))


def _finite_invoke_output(output: Any) -> Any:
    """Dump with Pydantic's JSON encoding after rejecting NaN/Infinity as classic invoke does.

    Pydantic's JSON modes rewrite non-finite floats to ``null`` (also inside nested models), so
    the Python-mode dump is checked with ``json.dumps(allow_nan=False)`` first.
    """
    response = InvokeResponse(output=output)
    json.dumps(response.model_dump(mode="python"), default=_inspect_default, allow_nan=False)
    return json.loads(response.model_dump_json())["output"]


# ------------------------------------------------------------------
# The true-streaming SSE generator (extension-independent, fully testable)
# ------------------------------------------------------------------


async def _await_sync_worker(task: asyncio.Task[Any]) -> Any:
    """Delay cancellation until one synchronous iterator operation finishes."""
    caller = asyncio.current_task()
    cancellation_count = caller.cancelling() if caller is not None else 0
    cancellation: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            cancellation = exc
        except Exception:
            break
    if cancellation is None and caller is not None and caller.cancelling() > cancellation_count:
        # Cancellation was requested while the worker was finishing, so the
        # shield never delivered it. A pre-existing nonzero counter alone is
        # not a new cancellation request.
        cancellation = asyncio.CancelledError()
    try:
        result = task.result()
    except Exception:
        if cancellation is not None:
            raise cancellation from None
        raise
    if cancellation is not None:
        raise cancellation
    return result


def _pull_sync(iterator: Any, sentinel: object) -> tuple[Any, BaseException | None]:
    """Pull one item in the worker thread, transporting non-Exception outcomes.

    A custom iterator may raise ``GeneratorExit`` (a ``BaseException``). Returning it
    as a value keeps it from being thrown into the running async generator, so
    cleanup can finish first and the consumer re-raises it afterwards.
    """
    try:
        return next(iterator, sentinel), None
    except Exception:
        raise
    except BaseException as exc:
        return sentinel, exc


def _setup_sync(
    method: Any, input_: Any, config: dict[str, Any], stream_kwargs: dict[str, Any]
) -> tuple[Any, BaseException | None]:
    """Run synchronous stream setup in the worker thread.

    Like :func:`_pull_sync`, non-``Exception`` outcomes are transported as
    values: a ``GeneratorExit`` raised at an await point inside the async
    generator would be treated as a close request and bypass the consumer's
    error sanitization, so it is re-raised synchronously by the caller.
    """
    try:
        return method(input_, config=config, **stream_kwargs), None
    except BaseException as exc:
        return None, exc


async def _aiter_graph_events(
    graph: Any,
    input_: JsonValue | dict[str, Any] | Command[Any],
    config: dict[str, Any],
    stream_mode: str | Sequence[str],
    version_kwargs: dict[str, Any],
    *,
    async_mode: bool,
    execution_method: Any = None,
) -> AsyncGenerator[Any, None]:
    """Yield graph stream events incrementally for sync or async graphs.

    An :class:`AsyncStreamableGraph` is consumed with ``async for``. A
    synchronous :class:`StreamableGraph` is pulled one item at a time via
    :func:`asyncio.to_thread`, so a blocking sync generator never stalls the
    event loop between chunks (preserving incremental delivery).
    """
    use_async = async_mode and isinstance(graph, AsyncStreamableGraph)
    method = (
        execution_method
        if execution_method is not None
        else (graph.astream if use_async else graph.stream)
    )
    stream_kwargs: dict[str, Any] = {"stream_mode": stream_mode, **version_kwargs}
    if use_async:
        iterator = method(input_, config=config, **stream_kwargs)
    else:
        # Synchronous setup may block (I/O, graph construction), so it runs
        # in a worker thread like each pull. Ownership is retained until
        # setup finishes; an iterator created during cancellation is closed
        # before the cancellation propagates.
        setup_worker = asyncio.create_task(
            asyncio.to_thread(_setup_sync, method, input_, config, stream_kwargs)
        )
        try:
            iterator, setup_error = await _await_sync_worker(setup_worker)
        except BaseException:
            if (
                setup_worker.done()
                and not setup_worker.cancelled()
                and setup_worker.exception() is None
            ):
                created, _ = setup_worker.result()
                close = getattr(created, "close", None)
                if close is not None:
                    try:
                        await _await_sync_worker(asyncio.create_task(asyncio.to_thread(close)))
                    except Exception as exc:
                        logger.error(
                            "Graph iterator cleanup failed (%s); preserving primary error",
                            type(exc).__name__,
                        )
            raise
        if setup_error is not None:
            raise setup_error
    primary_error: BaseException | None = None
    transported: BaseException | None = None
    try:
        if use_async:
            async for event in iterator:
                yield event
        else:
            sentinel = object()
            while True:
                worker = asyncio.create_task(asyncio.to_thread(_pull_sync, iterator, sentinel))
                item, transported = await _await_sync_worker(worker)
                if transported is not None:
                    primary_error = transported
                    break
                if item is sentinel:
                    break
                yield item
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            close = getattr(iterator, "aclose" if use_async else "close", None)
            if close is not None:
                if use_async:
                    await close()
                else:
                    worker = asyncio.create_task(asyncio.to_thread(close))
                    await _await_sync_worker(worker)
        except Exception as exc:
            if primary_error is None:
                raise
            # Log only the type: cleanup messages may carry sensitive
            # payloads, and the primary error must propagate unchanged.
            logger.error(
                "Graph iterator cleanup failed (%s); preserving primary error",
                type(exc).__name__,
            )
    if transported is not None:
        raise transported


def _format_data_event(
    event: Any,
    *,
    structural: bool = False,
    structural_data: bool = False,
    native_json: bool = False,
) -> str:
    """Serialize one graph event as an SSE ``data`` frame (native wire format)."""
    serialized = dumps_native_stream(
        event if structural or isinstance(event, dict) else {"data": str(event)},
        structural=structural_data,
        native_json=native_json,
    )
    return f"event: data\ndata: {serialized}\n\n"


async def _sse_event_stream(
    *,
    graph: Any,
    graph_name: str,
    input_: JsonValue | dict[str, Any] | Command[Any],
    config: dict[str, Any],
    stream_mode: str | Sequence[str],
    version_kwargs: dict[str, Any],
    thread_id: str | None,
    lock_token: str | None,
    thread_lock: ThreadLock,
    observer: RunObserver,
    ctx: RunContext,
    max_stream_events: int,
    async_mode: bool = False,
    prime: bool = False,
    guard: OwnershipGuard | None = None,
    subgraphs: bool = False,
    structural_data: bool = False,
    execution_method: Any = None,
    native_json: bool = False,
) -> AsyncIterator[str]:
    """Produce a true-streaming SSE body, one frame at a time.

    Contract (mirrors the native buffered handler's event vocabulary, but each
    frame is flushed as produced):

    - ``event: data`` per graph event, encoded exactly like the buffered path.
    - ``event: error`` if the graph raises **after** streaming has begun, or if
      the ``max_stream_events`` safety cap is hit — followed by ``event: end``.
    - ``event: end`` terminates every completed stream.

    Safety-cap note (replaces ``LangGraphApp.max_stream_response_bytes``): a
    true stream is never buffered, so a byte cap on a materialized body is
    meaningless. Instead ``max_stream_events`` bounds the number of frames a
    single run may emit; exceeding it emits an ``error`` frame and stops.

    The thread lock covers graph execution, not only the HTTP response. For a
    synchronous graph, cancellation waits for the one in-flight ``next()``
    worker to finish, closes the iterator without racing that worker, then
    releases the token exactly once before propagating cancellation.

    When ``guard`` is given and the stream is exhausted normally (not cut short
    by the event cap, a client disconnect or cancellation), the guard is
    checked once more before the terminal ``end`` frame; detected loss is then
    reported through the ordinary ``error`` frame path.
    """
    stream_error: BaseException | None = None
    error_frame: str | None = None
    count = 0

    def sanitize_error(error: BaseException) -> BaseException:
        return safe_execution_error(error, version_kwargs, resume=isinstance(input_, Command))

    events = _aiter_graph_events(
        graph,
        input_,
        config,
        stream_mode,
        version_kwargs,
        async_mode=async_mode,
        execution_method=execution_method,
    )
    try:
        if prime:
            yield ""
        if isinstance(input_, Command):
            check_ownership_guard(guard)
        async for event in events:
            if count >= max_stream_events:
                stream_error = RuntimeError(f"stream exceeded max events ({max_stream_events})")
                payload = json.dumps(
                    {
                        "error": f"stream exceeded max events ({max_stream_events})",
                        "request_id": ctx.run_id,
                    }
                )
                yield f"event: error\ndata: {payload}\n\n"
                break
            yield _format_data_event(
                event,
                structural_data=structural_data or version_kwargs.get("version") == "v2",
                native_json=native_json,
                structural=native_json
                or isinstance(stream_mode, list)
                or (
                    stream_mode == "messages"
                    and isinstance(event, (tuple, list))
                    and len(event) == 2
                    and isinstance(event[0], BaseMessage)
                    and isinstance(event[1], dict)
                )
                or subgraphs
                or version_kwargs.get("subgraphs") is True,
            )
            count += 1
        else:
            check_ownership_guard(guard)
    except asyncio.CancelledError as exc:
        logger.info("Graph %s stream cancelled (client disconnect)", graph_name)
        stream_error = exc
        raise sanitize_error(exc) from None
    except GeneratorExit as exc:
        stream_error = exc
        raise sanitize_error(exc) from None
    except Exception as exc:
        stream_error = sanitize_error(exc)
        logger.error(
            "Graph %s stream failed",
            graph_name,
            exc_info=(type(stream_error), stream_error, stream_error.__traceback__),
        )
        payload = json.dumps({"error": "stream processing failed", "request_id": ctx.run_id})
        error_frame = f"event: error\ndata: {payload}\n\n"
    except BaseException as exc:
        stream_error = exc
        raise
    finally:
        primary_error = stream_error
        cleanup_cancellation: BaseException | None = None
        try:
            try:
                await events.aclose()
            except BaseException as exc:
                cleanup_error = sanitize_error(exc)
                logger.error(
                    "Graph %s stream cleanup (aclose) failed",
                    graph_name,
                    exc_info=(type(cleanup_error), cleanup_error, cleanup_error.__traceback__),
                )
                if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
                    cleanup_cancellation = exc
                    if not isinstance(primary_error, (asyncio.CancelledError, GeneratorExit)):
                        if primary_error is None:
                            stream_error = exc
                        raise cleanup_error from None
                if primary_error is None:
                    stream_error = cleanup_error
                    if not isinstance(exc, Exception):
                        raise
            finally:
                if lock_token is not None and thread_id is not None:
                    try:
                        await release_thread_lock(thread_lock, graph_name, thread_id, lock_token)
                    except BaseException as exc:
                        if isinstance(exc, (asyncio.CancelledError, GeneratorExit)) and (
                            cleanup_cancellation is None
                            and not isinstance(
                                primary_error, (asyncio.CancelledError, GeneratorExit)
                            )
                        ):
                            stream_error = (
                                sanitize_error(exc) if stream_error is None else stream_error
                            )
                            raise sanitize_error(exc) from None
                        if primary_error is None and stream_error is None:
                            stream_error = sanitize_error(exc)
                            raise stream_error from None
                        release_error = sanitize_error(exc)
                        logger.error(
                            "Graph %s stream lock release failed",
                            graph_name,
                            exc_info=(
                                type(release_error),
                                release_error,
                                release_error.__traceback__,
                            ),
                        )
        finally:
            terminal_error = primary_error or stream_error
            if terminal_error is not None:
                safe_observer_call(
                    observer,
                    "on_run_failed",
                    finish_context(ctx),
                    sanitize_error(terminal_error),
                    redact_errors="context" in version_kwargs,
                )
            else:
                safe_observer_call(observer, "on_run_completed", finish_context(ctx))

    if error_frame is not None:
        yield error_frame
    yield "event: end\ndata: {}\n\n"


# ------------------------------------------------------------------
# The app
# ------------------------------------------------------------------


@dataclass
class StreamingLangGraphApp:
    """Deploy LangGraph graphs as Azure Functions with **true** HTTP streaming.

    Usage::

        from azure_functions_langgraph.streaming import StreamingLangGraphApp

        app = StreamingLangGraphApp()
        app.register(graph=compiled_graph, name="my_agent")
        func_app = app.function_app

    Auto-registers:

    - ``POST /api/graphs/{name}/invoke`` — synchronous invocation (JSON body)
    - ``POST /api/graphs/{name}/stream`` — **true** incremental SSE stream
    - ``GET /api/health`` — anonymous liveness probe (``{"status": "ok"}``)
    - ``GET /api/health/details`` — registered-graph inventory (protected)

    Requires the ``streaming`` extra and Azure Functions runtime 4.34.1+ (see
    the module docstring for the full prerequisite list). Accessing
    :attr:`function_app` without the extra installed raises a friendly
    :class:`ImportError`.

    ``authorize`` is a keyword-only, optional ``StreamingThreadAuthorizer``.
    It receives the original ASGI request in ``StreamingAuthorizationContext``
    and checks RUN once after validation, before graph/checkpoint work, locks,
    or deferred response execution. No callback preserves permissive access.
    """

    auth_level: func.AuthLevel = func.AuthLevel.FUNCTION
    health_auth_level: func.AuthLevel = func.AuthLevel.ANONYMOUS
    health_details_auth_level: func.AuthLevel | None = None
    max_request_body_bytes: int = 1024 * 1024
    max_input_depth: int = 32
    max_input_nodes: int = 10_000
    # Replaces LangGraphApp.max_stream_response_bytes: a true stream is not
    # buffered, so it is bounded by a per-run event count instead of a body size.
    max_stream_events: int = 100_000
    thread_lock: ThreadLock | None = None
    observer: RunObserver | None = None
    route_prefix: str = "/api"
    authorize: StreamingThreadAuthorizer | None = field(default=None, kw_only=True, repr=False)
    _registrations: dict[str, _StreamRegistration] = field(default_factory=dict)
    _function_app: func.FunctionApp | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.auth_level == func.AuthLevel.ANONYMOUS:
            warnings.warn(
                "StreamingLangGraphApp is using ANONYMOUS auth. Endpoints are "
                "publicly accessible without authentication.\n"
                "  Recommended: StreamingLangGraphApp(auth_level=func.AuthLevel.FUNCTION)",
                UserWarning,
                stacklevel=2,
            )
        if not self.route_prefix.startswith("/"):
            self.route_prefix = "/" + self.route_prefix
        self.route_prefix = self.route_prefix.rstrip("/") or "/"
        if self.thread_lock is None:
            self.thread_lock = InProcessThreadLock()
        if self.observer is None:
            self.observer = NoOpRunObserver()
        check_declared_lock_backend("StreamingLangGraphApp", self.thread_lock, os.environ)

    def register(
        self,
        graph: Any,
        name: str,
        description: str | None = None,
        stream: bool = True,
        auth_level: func.AuthLevel | None = None,
        *,
        request_model: type[Any] | None = None,
        response_model: type[Any] | None = None,
        async_mode: bool = False,
        allowed_configurable_keys: Iterable[str] = frozenset(),
        native_json: bool = False,
        context_factory: Callable[[StreamingAuthorizationContext], object] | None = None,
    ) -> None:
        """Register a compiled LangGraph graph (mirrors ``LangGraphApp.register``).

        Args:
            context_factory: Server-owned runtime context resolved once after RUN
                authorization, before locks. All ASGI routes await awaitable results,
                including when the selected graph method is synchronous.
            graph: Any object satisfying the graph protocol (invoke/stream).
            name: Unique name for this graph (used in URL routes).
            description: Optional human-readable description.
            stream: Whether to enable the true-streaming endpoint for this graph.
            auth_level: Override app-level auth for this graph's endpoints.
            request_model: Optional Pydantic model class for request body (metadata only).
            response_model: Optional Pydantic model class for response body (metadata only).
            async_mode: Route invoke/stream through the async graph methods.
            native_json: Opt in to JSON invoke/stream input/output, including
                explicit null continuation. Defaults to the legacy dict contract.
            allowed_configurable_keys: Explicit client-selectable keys beneath
                ``config.configurable``, in addition to ``thread_id``. Internal
                ``__*`` names and top-level execution controls remain forbidden.

        Raises:
            TypeError: If *graph* lacks invoke/ainvoke, or ``async_mode=True``
                but the graph has no ``ainvoke``, or a supplied model is not a
                Pydantic ``BaseModel`` subclass.
            ValueError: If *name* is already registered or invalid.
        """
        has_sync_invoke = isinstance(graph, InvocableGraph)
        has_async_invoke = isinstance(graph, AsyncInvocableGraph)
        if async_mode and not has_async_invoke:
            raise TypeError(
                f"async_mode=True requires an ainvoke() method. Got {type(graph).__name__}"
            )
        if not has_sync_invoke and not has_async_invoke:
            raise TypeError(
                f"Graph must have an invoke() or ainvoke() method. Got {type(graph).__name__}"
            )
        validate_optional_model(request_model, "request_model")
        validate_optional_model(response_model, "response_model")
        name_err = validate_graph_name(name)
        if name_err:
            raise ValueError(name_err)
        if name in self._registrations:
            raise ValueError(f"Graph {name!r} is already registered")
        self._registrations[name] = _StreamRegistration(
            graph=graph,
            name=name,
            description=description,
            stream_enabled=stream,
            async_mode=async_mode,
            auth_level=auth_level,
            request_model=request_model,
            response_model=response_model,
            allowed_configurable_keys=snapshot_allowed_configurable_keys(allowed_configurable_keys),
            native_json=native_json,
            context_factory=context_factory,
        )
        self._function_app = None

    @property
    def function_app(self) -> func.FunctionApp:
        """Return an ``azure.functions.FunctionApp`` with all streaming routes wired.

        Raises:
            ImportError: If the ``streaming`` extra (FastAPI extension) is not
                installed — the message names the extra to install.
        """
        if self._function_app is None:
            self._function_app = self._build_function_app()
        return self._function_app

    @property
    def _resolved_health_details_auth_level(self) -> func.AuthLevel:
        if self.health_details_auth_level is None:
            return self.auth_level
        return self.health_details_auth_level

    def _effective_auth_level(self, reg: _StreamRegistration) -> func.AuthLevel:
        if reg.auth_level is not None:
            return reg.auth_level
        return self.auth_level

    @staticmethod
    def _is_async(reg: _StreamRegistration) -> bool:
        """Whether a graph is served through the async invoke/stream path."""
        return reg.async_mode or not isinstance(reg.graph, InvocableGraph)

    # ------------------------------------------------------------------
    # Route building
    # ------------------------------------------------------------------

    def _scoped_thread_lock(self) -> ThreadLock | None:
        """Return ``thread_lock`` keyed by checkpoint-storage scope (see ``locks._scope``)."""
        if self.thread_lock is None:
            return None

        def scope_of(name: str) -> str:
            reg = self._registrations.get(name)
            return graph_lock_scope(name, reg.graph) if reg else name

        return scope_thread_lock(self.thread_lock, scope_of)

    def _build_function_app(self) -> func.FunctionApp:
        # Same single validation pass as LangGraphApp, before any route exists (#880).
        enforce_topology(
            build_topology_plan(
                app_label="StreamingLangGraphApp",
                app_auth_level=self.auth_level,
                platform_compat=False,
                async_runs=False,
                thread_store=None,
                thread_lock=self.thread_lock,
                registrations=self._registrations,
                sb_registrations={},
                environ=os.environ,
            ),
            stacklevel=4,
        )
        ext = _import_fastapi_extension()
        Request = ext.Request
        JSONResponse = ext.JSONResponse
        StreamingResponse = ext.StreamingResponse

        app = func.FunctionApp(http_auth_level=self.auth_level)
        observer = self.observer or NoOpRunObserver()
        thread_lock = self._scoped_thread_lock()
        if thread_lock is None:  # pragma: no cover - invariant set in __post_init__
            raise RuntimeError("thread_lock is None; __post_init__ did not run")

        # --- Health endpoints -----------------------------------------
        async def health(req: Any) -> Any:
            return JSONResponse(content=json.loads(HealthStatus().model_dump_json()))

        health.__annotations__["req"] = Request
        health.__annotations__["return"] = JSONResponse
        app.function_name(name="aflg_health")(
            app.route(
                route=_ROUTE_HEALTH,
                methods=["GET"],
                auth_level=self.health_auth_level,
            )(health)
        )

        async def health_details(req: Any) -> Any:
            from azure_functions_langgraph.contracts import GraphInfo

            graphs = [
                GraphInfo(
                    name=reg.name,
                    description=reg.description,
                    has_checkpointer=has_checkpointer(reg.graph),
                )
                for reg in self._registrations.values()
            ]
            body = HealthResponse(graphs=graphs)
            return JSONResponse(content=json.loads(body.model_dump_json()))

        health_details.__annotations__["req"] = Request
        health_details.__annotations__["return"] = JSONResponse
        app.function_name(name="aflg_health_details")(
            app.route(
                route=_ROUTE_HEALTH_DETAILS,
                methods=["GET"],
                auth_level=self._resolved_health_details_auth_level,
            )(health_details)
        )

        # --- Per-graph endpoints --------------------------------------
        for reg in self._registrations.values():
            self._register_invoke(app, reg, Request, JSONResponse, observer, thread_lock)
            if reg.stream_enabled:
                self._register_stream(
                    app, reg, Request, JSONResponse, StreamingResponse, observer, thread_lock
                )

        return app

    def _register_invoke(
        self,
        app: func.FunctionApp,
        reg: _StreamRegistration,
        Request: Any,
        JSONResponse: Any,
        observer: RunObserver,
        thread_lock: ThreadLock,
    ) -> None:
        captured = reg
        is_async = self._is_async(reg)
        effective_auth = self._effective_auth_level(reg)
        route = _ROUTE_INVOKE.format(name=reg.name)
        fn_name = f"aflg_{reg.name}_invoke"

        async def invoke(req: Any) -> Any:
            return await self._handle_invoke(
                req, captured, is_async, JSONResponse, observer, thread_lock
            )

        invoke.__annotations__["req"] = Request
        invoke.__annotations__["return"] = JSONResponse
        app.function_name(name=fn_name)(
            app.route(route=route, methods=["POST"], auth_level=effective_auth)(invoke)
        )

    def _register_stream(
        self,
        app: func.FunctionApp,
        reg: _StreamRegistration,
        Request: Any,
        JSONResponse: Any,
        StreamingResponse: Any,
        observer: RunObserver,
        thread_lock: ThreadLock,
    ) -> None:
        captured = reg
        is_async = self._is_async(reg)
        effective_auth = self._effective_auth_level(reg)
        route = _ROUTE_STREAM.format(name=reg.name)
        fn_name = f"aflg_{reg.name}_stream"

        async def stream(req: Any) -> Any:
            return await self._handle_stream(
                req, captured, is_async, JSONResponse, StreamingResponse, observer, thread_lock
            )

        stream.__annotations__["req"] = Request
        stream.__annotations__["return"] = StreamingResponse
        app.function_name(name=fn_name)(
            app.route(route=route, methods=["POST"], auth_level=effective_auth)(stream)
        )

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    async def _handle_invoke(
        self,
        req: Any,
        reg: _StreamRegistration,
        is_async: bool,
        JSONResponse: Any,
        observer: RunObserver,
        thread_lock: ThreadLock,
    ) -> Any:
        has_cp = has_checkpointer(reg.graph)
        ctx = new_run_context(
            reg.name,
            "invoke",
            transport="streaming",
            has_checkpointer=has_cp,
            lock_backend=type(thread_lock).__name__,
            run_id=request_id_from_headers(getattr(req, "headers", {})),
        )

        body = await _read_json_body(req, max_request_body_bytes=self.max_request_body_bytes)
        if isinstance(body, _JsonError):
            return self._reject(JSONResponse, observer, ctx, "invalid_request", body)
        parsed = _validate_request(
            body,
            NativeJsonInvokeRequest if reg.native_json else InvokeRequest,
            has_checkpointer=has_cp and getattr(reg.graph, "checkpointer", None) is not False,
            allowed_configurable_keys=reg.allowed_configurable_keys,
            graph=reg.graph,
            max_input_depth=self.max_input_depth,
            max_input_nodes=self.max_input_nodes,
        )
        if isinstance(parsed, _JsonError):
            return self._reject(JSONResponse, observer, ctx, "invalid_request", parsed)
        request = parsed

        config, thread_id, plan_err = plan_run_config(request.config, reg.graph)
        if plan_err:
            return self._reject(
                JSONResponse, observer, ctx, "invalid_config", _JsonError(400, plan_err)
            )
        authorization = StreamingAuthorizationContext(
            AuthorizationAction.RUN, reg.name, thread_id, req
        )
        status = await _authorization_status(self.authorize, authorization)
        if status is not None:
            return self._reject(
                JSONResponse,
                observer,
                ctx,
                "authorization_denied",
                _JsonError(status, "Access denied"),
            )
        ctx = dataclasses.replace(ctx, thread_id=thread_id)
        method = reg.graph.ainvoke if is_async else reg.graph.invoke
        version_kwargs, version_err = negotiate_version(method, request.version, reg.name)
        if version_err:
            return self._reject(
                JSONResponse,
                observer,
                ctx,
                "unsupported_version",
                _JsonError(VERSION_UNSUPPORTED_STATUS, version_err),
            )
        context_kwargs = await prepare_context_async(method, reg.context_factory, authorization)
        if isinstance(context_kwargs, Rejection):
            return self._reject(
                JSONResponse, observer, ctx, "runtime_context_failed", _JsonError(*context_kwargs)
            )

        lock_thread_id = thread_id if has_cp else None
        started = False
        invoke_error: BaseException | None = None
        execution_error: BaseException | None = None
        try:
            async with async_thread_lock(thread_lock, reg.name, lock_thread_id) as lock_token:
                if lock_thread_id is not None and lock_token is None:
                    return self._reject(
                        JSONResponse,
                        observer,
                        ctx,
                        "lock_contention",
                        _JsonError(
                            409, f"Thread {thread_id!r} is currently in use by another request"
                        ),
                    )
                safe_observer_call(observer, "on_run_started", ctx)
                started = True
                try:
                    run_config, guard = guard_run_config(
                        thread_lock, reg.name, lock_thread_id, lock_token, config
                    )
                    if request.command is not None:
                        check_ownership_guard(guard)
                    if is_async:
                        result = await method(
                            decode_invoke_input(request),
                            config=run_config,
                            **version_kwargs,
                            **context_kwargs,
                        )
                    else:
                        result = await run_sync_retaining_ownership(
                            lambda: method(
                                decode_invoke_input(request),
                                config=run_config,
                                **version_kwargs,
                                **context_kwargs,
                            )
                        )
                    check_ownership_guard(guard)
                except BaseException as exc:
                    execution_error = exc
                    raise
            if reg.native_json:
                result = (
                    _serialize_graph_output(result, redact_errors="context" in context_kwargs)
                    if dataclasses.is_dataclass(result)
                    else result
                )
                return JSONResponse(
                    content=json.loads(
                        dumps_native_invoke(
                            {"output": result}, allow_nan=False, dataclass_values=True
                        )
                    ),
                    status_code=200,
                )
            output = _serialize_graph_output(result, redact_errors="context" in context_kwargs)
            return JSONResponse(
                content={
                    "output": encode_interrupts(
                        output,
                        _finite_invoke_output(output),
                    )
                },
                status_code=200,
            )
        except BaseException as exc:
            if not started and isinstance(exc, Exception):
                # Only the lock acquisition can raise before the run starts.
                report_lock_acquire_failure(
                    observer,
                    ctx,
                    reg.name,
                    exc,
                    redact_errors="context" in context_kwargs,
                )
                return self._json_error(JSONResponse, 500, LOCK_ACQUIRE_FAILED_DETAIL, ctx.run_id)
            invoke_error = (
                execution_error if isinstance(exc, Exception) and execution_error else exc
            )
            if not isinstance(invoke_error, Exception):
                raise safe_execution_error(
                    invoke_error, context_kwargs, resume=request.command is not None
                ) from None
            invoke_error = safe_execution_error(
                invoke_error, context_kwargs, resume=request.command is not None
            )
            logger.error(
                "Graph %s invoke failed",
                reg.name,
                exc_info=(type(invoke_error), invoke_error, invoke_error.__traceback__),
            )
            return self._json_error(JSONResponse, 500, "Graph execution failed", ctx.run_id)
        finally:
            if started:
                if invoke_error is not None:
                    safe_observer_call(
                        observer,
                        "on_run_failed",
                        finish_context(ctx),
                        safe_execution_error(
                            invoke_error, context_kwargs, resume=request.command is not None
                        ),
                        redact_errors="context" in context_kwargs,
                    )
                else:
                    safe_observer_call(observer, "on_run_completed", finish_context(ctx))

    async def _handle_stream(
        self,
        req: Any,
        reg: _StreamRegistration,
        is_async: bool,
        JSONResponse: Any,
        StreamingResponse: Any,
        observer: RunObserver,
        thread_lock: ThreadLock,
    ) -> Any:
        has_cp = has_checkpointer(reg.graph)
        ctx = new_run_context(
            reg.name,
            "stream",
            transport="streaming",
            has_checkpointer=has_cp,
            lock_backend=type(thread_lock).__name__,
            run_id=request_id_from_headers(getattr(req, "headers", {})),
        )

        streamable = isinstance(reg.graph, AsyncStreamableGraph if is_async else StreamableGraph)
        if not streamable:
            return self._reject(
                JSONResponse,
                observer,
                ctx,
                "streaming_unsupported",
                _JsonError(501, f"Graph {reg.name!r} does not support streaming"),
            )

        body = await _read_json_body(req, max_request_body_bytes=self.max_request_body_bytes)
        if isinstance(body, _JsonError):
            return self._reject(JSONResponse, observer, ctx, "invalid_request", body)
        parsed = _validate_request(
            body,
            NativeJsonStreamRequest if reg.native_json else StreamRequest,
            has_checkpointer=has_cp and getattr(reg.graph, "checkpointer", None) is not False,
            allowed_configurable_keys=reg.allowed_configurable_keys,
            graph=reg.graph,
            max_input_depth=self.max_input_depth,
            max_input_nodes=self.max_input_nodes,
        )
        if isinstance(parsed, _JsonError):
            return self._reject(JSONResponse, observer, ctx, "invalid_request", parsed)
        request = parsed

        config, thread_id, plan_err = plan_run_config(request.config, reg.graph)
        if plan_err:
            return self._reject(
                JSONResponse, observer, ctx, "invalid_config", _JsonError(400, plan_err)
            )
        authorization = StreamingAuthorizationContext(
            AuthorizationAction.RUN, reg.name, thread_id, req
        )
        status = await _authorization_status(self.authorize, authorization)
        if status is not None:
            return self._reject(
                JSONResponse,
                observer,
                ctx,
                "authorization_denied",
                _JsonError(status, "Access denied"),
            )
        ctx = dataclasses.replace(ctx, thread_id=thread_id)
        method = reg.graph.astream if is_async else reg.graph.stream
        stream_plan = prepare_stream_kwargs(
            method, request, reg.name, has_context=reg.context_factory is not None
        )
        version_kwargs, stream_error_detail = stream_plan.kwargs, stream_plan.error
        if stream_error_detail:
            return self._reject(
                JSONResponse,
                observer,
                ctx,
                stream_error_detail.reason,
                _JsonError(422, stream_error_detail.detail),
            )
        ctx = dataclasses.replace(
            ctx,
            stream_mode=tuple(dict.fromkeys(request.stream_mode))
            if isinstance(request.stream_mode, list)
            else request.stream_mode,
        )
        context_kwargs = await prepare_context_async(method, reg.context_factory, authorization)
        if isinstance(context_kwargs, Rejection):
            return self._reject(
                JSONResponse, observer, ctx, "runtime_context_failed", _JsonError(*context_kwargs)
            )

        from azure_functions_langgraph._stream_response import DeferredStreamingResponse

        async def prepare() -> Any:
            return await self._prepare_stream_response(
                reg,
                request,
                config,
                thread_id,
                has_cp,
                is_async,
                {**version_kwargs, **context_kwargs},
                JSONResponse,
                StreamingResponse,
                observer,
                thread_lock,
                ctx,
                subgraphs=stream_plan.subgraphs,
                structural_data=stream_plan.structural,
                execution_method=method,
            )

        return DeferredStreamingResponse(prepare, ctx.run_id)

    async def _prepare_stream_response(
        self,
        reg: _StreamRegistration,
        request: StreamRequest | NativeJsonStreamRequest,
        config: dict[str, Any],
        thread_id: str | None,
        has_cp: bool,
        is_async: bool,
        version_kwargs: dict[str, Any],
        JSONResponse: Any,
        StreamingResponse: Any,
        observer: RunObserver,
        thread_lock: ThreadLock,
        ctx: RunContext,
        *,
        subgraphs: bool = False,
        structural_data: bool = False,
        execution_method: Any = None,
    ) -> Any:
        lock_thread_id = thread_id if has_cp else None
        lock_token: str | None = None
        if lock_thread_id is not None:
            try:
                lock_token = await acquire_thread_lock(thread_lock, reg.name, lock_thread_id)
            except Exception as exc:
                report_lock_acquire_failure(
                    observer,
                    ctx,
                    reg.name,
                    exc,
                    redact_errors="context" in version_kwargs,
                )
                return self._json_error(JSONResponse, 500, LOCK_ACQUIRE_FAILED_DETAIL, ctx.run_id)
            if lock_token is None:
                return self._reject(
                    JSONResponse,
                    observer,
                    ctx,
                    "lock_contention",
                    _JsonError(409, f"Thread {thread_id!r} is currently in use by another request"),
                )

        safe_observer_call(observer, "on_run_started", ctx)
        try:
            run_config, guard = guard_run_config(
                thread_lock, reg.name, lock_thread_id, lock_token, config
            )
            generator = _sse_event_stream(
                graph=reg.graph,
                graph_name=reg.name,
                input_=decode_invoke_input(request),
                config=run_config,
                stream_mode=request.stream_mode,
                version_kwargs=version_kwargs,
                thread_id=thread_id,
                lock_token=lock_token,
                thread_lock=thread_lock,
                observer=observer,
                ctx=ctx,
                max_stream_events=self.max_stream_events,
                async_mode=is_async,
                prime=True,
                guard=guard,
                subgraphs=subgraphs,
                structural_data=structural_data,
                execution_method=execution_method,
                native_json=reg.native_json,
            )
            response = StreamingResponse(
                generator,
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                    "X-Request-ID": ctx.run_id,
                },
            )
            await anext(generator)
            return response
        except BaseException as exc:
            resume = request.command is not None
            error = safe_execution_error(exc, version_kwargs, resume=resume)
            observed = safe_execution_error(exc, version_kwargs, resume=resume)
            try:
                if lock_token is not None and thread_id is not None:
                    await release_thread_lock(thread_lock, reg.name, thread_id, lock_token)
            except BaseException as release_exc:
                release_error = safe_execution_error(release_exc, version_kwargs)
                logger.error(
                    "Graph %s stream response cleanup failed",
                    reg.name,
                    exc_info=(type(release_error), release_error, release_error.__traceback__),
                )
            finally:
                safe_observer_call(
                    observer,
                    "on_run_failed",
                    finish_context(ctx),
                    observed,
                    redact_errors="context" in version_kwargs,
                )
            raise error from None

    # ------------------------------------------------------------------
    # Response helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _json_error(
        JSONResponse: Any,
        status_code: int,
        detail: str | list[ValidationErrorDetail],
        request_id: str | None = None,
    ) -> Any:
        from azure_functions_langgraph.contracts import ErrorResponse

        body = ErrorResponse(error="error", detail=detail, request_id=request_id)
        return JSONResponse(
            content=json.loads(body.model_dump_json()),
            status_code=status_code,
            headers={"X-Request-ID": request_id} if request_id is not None else None,
        )

    def _reject(
        self,
        JSONResponse: Any,
        observer: RunObserver,
        ctx: RunContext,
        reason: RunRejectedReason,
        err: _JsonError,
    ) -> Any:
        """Emit ``on_run_rejected`` for a pre-execution failure and return a JSON error."""
        safe_observer_call(observer, "on_run_rejected", finish_context(ctx), reason)
        return self._json_error(JSONResponse, err.status_code, err.detail, ctx.run_id)
