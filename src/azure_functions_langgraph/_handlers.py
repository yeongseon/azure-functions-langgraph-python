"""Internal request handlers for native graph endpoints.

These are standalone functions extracted from ``LangGraphApp`` to keep
``app.py`` focused on registration and route wiring.  Each function
receives only the explicit dependencies it needs — no reference to
``LangGraphApp`` itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AsyncExitStack
import dataclasses
from functools import partial
import json
import logging
from typing import Any, Protocol, TypeVar

import azure.functions as func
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
    prepare_context,
    prepare_context_async,
    prepare_stream_kwargs,
    report_lock_acquire_failure,
    safe_execution_error,
)
from azure_functions_langgraph._json import (
    dumps,
    dumps_native_invoke,
    dumps_native_stream,
    encode_interrupts,
)
from azure_functions_langgraph._native_json import (
    NativeJsonInvokeRequest,
    NativeJsonStateResponse,
    NativeJsonStreamRequest,
)
from azure_functions_langgraph._run_authorization import (
    native_authorization_status,
    native_authorization_status_async,
)
from azure_functions_langgraph._validation import (
    ValidationErrorDetail,
    sanitized_validation_errors,
    validate_body_size,
    validate_thread_id,
)
from azure_functions_langgraph.authorization import (
    AuthorizationAction,
    AuthorizationContext,
    ThreadAuthorizer,
    authorization_status,
    authorization_status_async,
)
from azure_functions_langgraph.contracts import (
    ErrorResponse,
    InvokeRequest,
    StateResponse,
    StreamRequest,
)
from azure_functions_langgraph.locks import ThreadLock
from azure_functions_langgraph.locks._async import async_thread_lock
from azure_functions_langgraph.locks.guard import check_ownership_guard, guard_run_config
from azure_functions_langgraph.observability import (
    NOOP_OBSERVER,
    RunContext,
    RunObserver,
    RunRejectedReason,
    finish_context,
    new_run_context,
    request_id_from_headers,
    safe_observer_call,
)
from azure_functions_langgraph.protocols import (
    AsyncStatefulGraph,
    AsyncStreamableGraph,
    StatefulGraph,
    StreamableGraph,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Shared helper
# ------------------------------------------------------------------


def _authorization_rejection(
    status: int | None, observer: RunObserver, ctx: RunContext
) -> func.HttpResponse | None:
    if status is None:
        return None
    return _reject(observer, ctx, "authorization_denied", _error_response(status, "Access denied"))


def _error_response(
    status_code: int,
    detail: str | list[ValidationErrorDetail],
    request_id: str | None = None,
) -> func.HttpResponse:
    body = ErrorResponse(error="error", detail=detail, request_id=request_id)
    return func.HttpResponse(
        body=body.model_dump_json(),
        mimetype="application/json",
        status_code=status_code,
        headers={"X-Request-ID": request_id} if request_id is not None else None,
    )


def _lock_acquire_failed(
    observer: RunObserver,
    ctx: RunContext,
    graph_name: str,
    exc: Exception,
    *,
    redact_errors: bool = False,
) -> func.HttpResponse:
    """Report a raising lock backend as a started-then-failed run with the standard 500."""
    report_lock_acquire_failure(observer, ctx, graph_name, exc, redact_errors=redact_errors)
    return _error_response(500, LOCK_ACQUIRE_FAILED_DETAIL, ctx.run_id)


_LOCK_RELEASE_FAILED_DETAIL = "Thread lock could not be released"


def _release_lock(
    thread_lock: ThreadLock,
    graph_name: str,
    thread_id: str,
    token: str,
    *,
    redact_errors: bool = False,
) -> Exception | None:
    """Release *token* once; log and return an ``Exception`` the backend raised.

    Called from a ``finally``, where an exception escaping would replace the run's own outcome
    (a computed result or the graph's failure). ``BaseException`` (cancellation, interpreter
    exit) is not caught.
    """
    try:
        thread_lock.release(graph_name, thread_id, token)
    except Exception as exc:
        error = RuntimeError(_LOCK_RELEASE_FAILED_DETAIL) if redact_errors else exc
        logger.error(
            "Graph %s thread lock release failed",
            graph_name,
            exc_info=(type(error), error, error.__traceback__),
        )
        return error
    return None


def _release_failure_recorder(
    graph_name: str, errors: list[Exception], *, redact_errors: bool = False
) -> Callable[[Exception], None]:
    """Return an ``async_thread_lock`` callback that logs a raising release and records it.

    The async handlers release the lock when their ``async with`` scope exits, so the failure
    is collected there and decided on afterwards, as ``_release_lock`` does for the sync ones.
    """

    def record(exc: Exception) -> None:
        error = RuntimeError(_LOCK_RELEASE_FAILED_DETAIL) if redact_errors else exc
        logger.error("Graph %s thread lock release failed", graph_name, exc_info=error)
        errors.append(error)

    return record


def _reject(
    observer: RunObserver,
    ctx: RunContext,
    reason: RunRejectedReason,
    response: func.HttpResponse,
) -> func.HttpResponse:
    """Emit ``on_run_rejected`` for a pre-execution rejection and return *response*."""
    safe_observer_call(observer, "on_run_rejected", finish_context(ctx), reason)
    payload = json.loads(response.get_body())
    payload["request_id"] = ctx.run_id
    return func.HttpResponse(
        body=json.dumps(payload),
        mimetype="application/json",
        status_code=response.status_code,
        headers={"X-Request-ID": ctx.run_id},
    )


def _report_cancelled_run(
    observer: RunObserver,
    ctx: RunContext,
    cancellation: BaseException,
    context_kwargs: dict[str, Any],
) -> None:
    """Pair a started run's cancellation with a terminal event, as the other surfaces do.

    The observer gets its own never-raised exception: propagating ``cancellation`` would attach
    a traceback and context to an object the observer may retain.
    """
    safe_observer_call(
        observer,
        "on_run_failed",
        finish_context(ctx),
        type(cancellation)(),
        redact_errors="context" in context_kwargs,
    )


async def _report_cancelled_exit(
    observer: RunObserver,
    ctx: RunContext,
    context_kwargs: dict[str, Any],
    run_started: list[bool],
    exc_type: type[BaseException] | None,
    exc: BaseException | None,
    tb: object,
) -> None:
    """Pair a started run that unwinds on cancellation or generator close with a terminal event."""
    if run_started and exc_type and issubclass(exc_type, (asyncio.CancelledError, GeneratorExit)):
        _report_cancelled_run(observer, ctx, exc_type(), context_kwargs)


async def _aclose_async_iterator(agen: Any) -> None:
    """Await ``agen.aclose()`` if the structural graph's iterator supports it.

    ``AsyncStreamableGraph.astream`` is typed to return ``AsyncIterator``,
    which does not guarantee ``aclose()`` -- a structural implementation may
    be a plain async iterator rather than an async generator. Breaking out of
    an ``async for`` loop does not itself await the generator's pending
    ``finally`` block; without an explicit ``aclose()`` inside the lock scope,
    that cleanup can run after the handler has already released the thread
    lock and returned (#650).
    """
    aclose = getattr(agen, "aclose", None)
    if aclose is not None:
        await aclose()


def _close_sync_iterator(iterator: Any, primary_error: BaseException | None) -> None:
    try:
        close = getattr(iterator, "close", None)
        if close is not None:
            close()
    except Exception as exc:
        if primary_error is None:
            raise
        # Log only the type: cleanup messages may carry sensitive payloads,
        # and the primary error must propagate unchanged.
        logger.error(
            "Graph iterator cleanup failed (%s); preserving primary error",
            type(exc).__name__,
        )


class _ParsableRequest(Protocol):
    """Structural type for the native invoke/stream request bodies."""

    @property
    def input(self) -> JsonValue | dict[str, Any]: ...

    config: dict[str, Any] | None

    @classmethod
    def model_validate(
        cls: type[_ParsableRequestT], obj: Any, *, context: Any = None
    ) -> _ParsableRequestT: ...


_ParsableRequestT = TypeVar("_ParsableRequestT", bound=_ParsableRequest)


def _parse_native_request(
    req: func.HttpRequest,
    model: type[_ParsableRequestT],
    *,
    max_request_body_bytes: int,
    max_input_depth: int,
    max_input_nodes: int,
    allowed_configurable_keys: frozenset[str] = frozenset(),
    has_checkpointer: bool = True,
    graph: Any = None,
) -> _ParsableRequestT | func.HttpResponse:
    """Parse and validate a native invoke/stream request body.

    Shared by ``handle_invoke`` and ``handle_stream``: enforces the body-size
    cap, JSON decoding, model validation, and structural depth/size checks on
    the ``input`` and ``config`` payloads. Returns the validated *model*
    instance on success, or a ``func.HttpResponse`` error otherwise.
    """
    raw_body = req.get_body()
    size_err = validate_body_size(raw_body, max_request_body_bytes)
    if size_err:
        return _error_response(413, size_err)

    try:
        body = req.get_json()
    except (ValueError, RecursionError):
        return _error_response(400, "Invalid JSON body")

    if issubclass(model, (InvokeRequest, NativeJsonInvokeRequest)):
        from azure_functions_langgraph._validation import validate_resume_structure

        if error := validate_resume_structure(
            body, max_depth=max_input_depth, max_nodes=max_input_nodes
        ):
            return _error_response(400, error)
    try:
        request = model.model_validate(body, context={"has_checkpointer": has_checkpointer})
    except ValidationError as exc:
        details = sanitized_validation_errors(
            exc, redact_command=issubclass(model, (InvokeRequest, NativeJsonInvokeRequest))
        )
        logger.debug("Native request validation failed: %s", details)
        return _error_response(422, details)

    rejection = admit_request_structure(
        request,
        max_depth=max_input_depth,
        max_nodes=max_input_nodes,
        allowed_configurable_keys=allowed_configurable_keys,
        graph=graph,
    )
    if rejection is not None:
        return _error_response(rejection.status, rejection.detail)
    return request


def _serialize_graph_output(result: Any, *, redact_errors: bool = False) -> dict[str, Any]:
    """Convert a graph invoke result to a JSON-serializable dict.

    Handles:
    - dict → pass through
    - Pydantic BaseModel → model_dump(mode="json")
    - dataclass → dataclasses.asdict() with interrupt leaves normalized
    - other → {"result": str(result)} with warning
    """
    if isinstance(result, dict):
        return result

    # Pydantic BaseModel
    model_dump = getattr(result, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json")  # type: ignore[no-any-return]
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.debug("model_dump failed: %s", "redacted" if redact_errors else exc)

    # dataclass
    if dataclasses.is_dataclass(result) and not isinstance(result, type):
        try:
            return dict(encode_interrupts(result, dataclasses.asdict(result)))
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.debug("dataclasses.asdict failed: %s", "redacted" if redact_errors else exc)

    # Fallback
    logger.warning(
        "Graph returned non-dict result of type %s; wrapping as {'result': str(...)}",
        type(result).__name__,
    )
    return {"result": str(result)}


# ------------------------------------------------------------------
# Invoke handler
# ------------------------------------------------------------------


def handle_invoke(
    req: func.HttpRequest,
    reg: Any,
    *,
    thread_lock: ThreadLock,
    max_request_body_bytes: int,
    max_input_depth: int,
    max_input_nodes: int,
    observer: RunObserver = NOOP_OBSERVER,
    authorize: ThreadAuthorizer | None = None,
) -> func.HttpResponse:
    """Handle a synchronous invoke request."""
    has_cp = has_checkpointer(reg.graph)
    ctx = new_run_context(
        reg.name,
        "invoke",
        has_checkpointer=has_cp,
        lock_backend=type(thread_lock).__name__,
        run_id=request_id_from_headers(req.headers),
    )
    request_model: type[InvokeRequest | NativeJsonInvokeRequest] = (
        NativeJsonInvokeRequest if getattr(reg, "native_json", False) else InvokeRequest
    )
    parsed = _parse_native_request(
        req,
        request_model,
        has_checkpointer=has_cp and getattr(reg.graph, "checkpointer", None) is not False,
        allowed_configurable_keys=getattr(reg, "allowed_configurable_keys", frozenset()),
        graph=reg.graph,
        max_request_body_bytes=max_request_body_bytes,
        max_input_depth=max_input_depth,
        max_input_nodes=max_input_nodes,
    )
    if isinstance(parsed, func.HttpResponse):
        return _reject(observer, ctx, "invalid_request", parsed)
    request = parsed

    config, thread_id, cfg_err = plan_run_config(request.config, reg.graph)
    if cfg_err:
        return _reject(observer, ctx, "invalid_config", _error_response(400, cfg_err))
    ctx = dataclasses.replace(ctx, thread_id=thread_id)
    authorization = AuthorizationContext(AuthorizationAction.RUN, reg.name, thread_id, req)
    status = native_authorization_status(authorize, authorization)
    if denial := _authorization_rejection(status, observer, ctx):
        return denial
    method = reg.graph.invoke
    version_kwargs, version_err = negotiate_version(method, request.version, reg.name)
    if version_err:
        return _reject(
            observer,
            ctx,
            "unsupported_version",
            _error_response(VERSION_UNSUPPORTED_STATUS, version_err),
        )
    context_kwargs = prepare_context(method, getattr(reg, "context_factory", None), authorization)
    if isinstance(context_kwargs, Rejection):
        return _reject(observer, ctx, "runtime_context_failed", _error_response(*context_kwargs))
    lock_token: str | None = None
    if has_cp and thread_id:
        try:
            lock_token = thread_lock.acquire(reg.name, thread_id)
        except Exception as exc:
            return _lock_acquire_failed(
                observer, ctx, reg.name, exc, redact_errors="context" in context_kwargs
            )
        if not lock_token:
            return _reject(
                observer,
                ctx,
                "lock_contention",
                _error_response(
                    409, f"Thread {thread_id!r} is currently in use by another request"
                ),
            )
    safe_observer_call(observer, "on_run_started", ctx)
    release_error: Exception | None = None
    execution_error: BaseException | None = None
    try:
        run_config, guard = guard_run_config(thread_lock, reg.name, thread_id, lock_token, config)
        if request.command is not None:
            check_ownership_guard(guard)
        result = method(
            decode_invoke_input(request), config=run_config, **version_kwargs, **context_kwargs
        )
        check_ownership_guard(guard)
        output = (
            result
            if getattr(reg, "native_json", False) and not dataclasses.is_dataclass(result)
            else _serialize_graph_output(result, redact_errors="context" in context_kwargs)
        )
        body = dumps_native_invoke(
            {"output": output},
            allow_nan=False,
            dataclass_prompts=getattr(reg, "native_json", False),
        )
    except Exception as exc:
        error = safe_execution_error(exc, context_kwargs, resume=request.command is not None)
        logger.error(
            "Graph %s invoke failed", reg.name, exc_info=(type(error), error, error.__traceback__)
        )
        execution_error = error
    finally:
        if lock_token is not None and thread_id is not None:
            release_error = _release_lock(
                thread_lock,
                reg.name,
                thread_id,
                lock_token,
                redact_errors="context" in context_kwargs,
            )

    if execution_error is not None:
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), execution_error)
        return _error_response(500, "Graph execution failed", ctx.run_id)
    if release_error is not None:
        # The graph finished, but its result is not handed out as a success: the lock state is
        # unknown and the run's effects may already have happened.
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), release_error)
        return _error_response(500, _LOCK_RELEASE_FAILED_DETAIL, ctx.run_id)

    safe_observer_call(observer, "on_run_completed", finish_context(ctx))
    return func.HttpResponse(
        body=body,
        mimetype="application/json",
        status_code=200,
        headers={"X-Request-ID": ctx.run_id},
    )


# ------------------------------------------------------------------
# Stream handler
# ------------------------------------------------------------------


def handle_stream(
    req: func.HttpRequest,
    reg: Any,
    *,
    thread_lock: ThreadLock,
    max_stream_response_bytes: int,
    max_request_body_bytes: int,
    max_input_depth: int,
    max_input_nodes: int,
    observer: RunObserver = NOOP_OBSERVER,
    authorize: ThreadAuthorizer | None = None,
) -> func.HttpResponse:
    """Handle a streaming request.

    Returns a **buffered** SSE-formatted response: all stream chunks are
    collected first, then returned in a single HTTP response. This is the
    classic ``HttpRequest``/``HttpResponse`` contract of ``LangGraphApp``, not
    a platform limit. Incrementally flushed streaming is served by the
    separate experimental ``StreamingLangGraphApp`` (``streaming`` extra); see
    "Streaming: buffered SSE and true streaming" in ``DESIGN.md``.
    """
    has_cp = has_checkpointer(reg.graph)
    ctx = new_run_context(
        reg.name,
        "stream",
        has_checkpointer=has_cp,
        lock_backend=type(thread_lock).__name__,
        run_id=request_id_from_headers(req.headers),
    )
    if not reg.stream_enabled:
        return _reject(
            observer,
            ctx,
            "streaming_unsupported",
            _error_response(501, f"Graph {reg.name!r} is configured as invoke-only"),
        )

    if not isinstance(reg.graph, StreamableGraph):
        return _reject(
            observer,
            ctx,
            "streaming_unsupported",
            _error_response(501, f"Graph {reg.name!r} does not support streaming"),
        )

    request_model: type[StreamRequest | NativeJsonStreamRequest] = (
        NativeJsonStreamRequest if getattr(reg, "native_json", False) else StreamRequest
    )
    parsed = _parse_native_request(
        req,
        request_model,
        has_checkpointer=has_cp and getattr(reg.graph, "checkpointer", None) is not False,
        allowed_configurable_keys=getattr(reg, "allowed_configurable_keys", frozenset()),
        graph=reg.graph,
        max_request_body_bytes=max_request_body_bytes,
        max_input_depth=max_input_depth,
        max_input_nodes=max_input_nodes,
    )
    if isinstance(parsed, func.HttpResponse):
        return _reject(observer, ctx, "invalid_request", parsed)
    request = parsed

    config, thread_id, cfg_err = plan_run_config(request.config, reg.graph)
    if cfg_err:
        return _reject(observer, ctx, "invalid_config", _error_response(400, cfg_err))
    ctx = dataclasses.replace(ctx, thread_id=thread_id)
    authorization = AuthorizationContext(AuthorizationAction.RUN, reg.name, thread_id, req)
    status = native_authorization_status(authorize, authorization)
    if denial := _authorization_rejection(status, observer, ctx):
        return denial
    method = getattr(reg.graph, "stream")
    stream_plan = prepare_stream_kwargs(
        method, request, reg.name, has_context=getattr(reg, "context_factory", None) is not None
    )
    version_kwargs, stream_error_detail = stream_plan.kwargs, stream_plan.error
    if stream_error_detail:
        return _reject(
            observer,
            ctx,
            stream_error_detail.reason,
            _error_response(422, stream_error_detail.detail),
        )
    ctx = dataclasses.replace(
        ctx,
        stream_mode=tuple(dict.fromkeys(request.stream_mode))
        if isinstance(request.stream_mode, list)
        else request.stream_mode,
    )
    context_kwargs = prepare_context(method, getattr(reg, "context_factory", None), authorization)
    if isinstance(context_kwargs, Rejection):
        return _reject(observer, ctx, "runtime_context_failed", _error_response(*context_kwargs))
    lock_token: str | None = None
    if has_cp and thread_id:
        try:
            lock_token = thread_lock.acquire(reg.name, thread_id)
        except Exception as exc:
            return _lock_acquire_failed(
                observer, ctx, reg.name, exc, redact_errors="context" in context_kwargs
            )
        if not lock_token:
            return _reject(
                observer,
                ctx,
                "lock_contention",
                _error_response(
                    409, f"Thread {thread_id!r} is currently in use by another request"
                ),
            )

    chunks: list[str] = []
    buffered_bytes = 0

    def _append_chunk(chunk: str) -> bool:
        nonlocal buffered_bytes
        chunk_bytes = len(chunk.encode())
        if buffered_bytes + chunk_bytes > max_stream_response_bytes:
            error_payload = json.dumps(
                {
                    "error": (
                        "stream response exceeded max buffered size "
                        f"({max_stream_response_bytes} bytes)"
                    ),
                    "request_id": ctx.run_id,
                }
            )
            chunks.append(f"event: error\ndata: {error_payload}\n\n")
            return False
        chunks.append(chunk)
        buffered_bytes += chunk_bytes
        return True

    stream_error: BaseException | None = None
    release_error: Exception | None = None
    safe_observer_call(observer, "on_run_started", ctx)
    try:
        run_config, guard = guard_run_config(thread_lock, reg.name, thread_id, lock_token, config)
        if request.command is not None:
            check_ownership_guard(guard)
        iterator = method(
            decode_invoke_input(request),
            config=run_config,
            **version_kwargs,
            **context_kwargs,
        )
        primary_error: BaseException | None = None
        try:
            for event in iterator:
                serialized = dumps_native_stream(
                    event,
                    structural=stream_plan.structural,
                    native_json=getattr(reg, "native_json", False),
                )
                if not _append_chunk(f"event: data\ndata: {serialized}\n\n"):
                    stream_error = RuntimeError("stream response exceeded max buffered size")
                    break
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            _close_sync_iterator(iterator, primary_error)
        if stream_error is None:
            check_ownership_guard(guard)
    except (asyncio.CancelledError, GeneratorExit) as exc:
        raise safe_execution_error(
            exc, context_kwargs, resume=request.command is not None
        ) from None
    except Exception as exc:
        error = safe_execution_error(exc, context_kwargs, resume=request.command is not None)
        logger.error(
            "Graph %s stream failed",
            reg.name,
            exc_info=(type(error), error, error.__traceback__),
        )
        if stream_error is None:
            stream_error = error
            error_payload = json.dumps(
                {"error": "stream processing failed", "request_id": ctx.run_id}
            )
            # Bounded terminal-frame allowance: the byte cap covers data
            # frames; exactly one terminal error frame (with a request_id
            # of at most 64 characters) plus the end frame may exceed it,
            # so an execution failure is never masked as a buffer overflow.
            chunks.append(f"event: error\ndata: {error_payload}\n\n")
    finally:
        if lock_token is not None and thread_id is not None:
            release_error = _release_lock(
                thread_lock,
                reg.name,
                thread_id,
                lock_token,
                redact_errors="context" in context_kwargs,
            )

    if release_error is not None and stream_error is None:
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), release_error)
        return _error_response(500, _LOCK_RELEASE_FAILED_DETAIL, ctx.run_id)

    chunks.append("event: end\ndata: {}\n\n")

    if stream_error is not None:
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), stream_error)
    else:
        safe_observer_call(observer, "on_run_completed", finish_context(ctx))

    return func.HttpResponse(
        body="".join(chunks),
        mimetype="text/event-stream",
        status_code=200,
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Request-ID": ctx.run_id,
        },
    )


# ------------------------------------------------------------------
# Async invoke handler
# ------------------------------------------------------------------


async def handle_invoke_async(
    req: func.HttpRequest,
    reg: Any,
    *,
    thread_lock: ThreadLock,
    max_request_body_bytes: int,
    max_input_depth: int,
    max_input_nodes: int,
    observer: RunObserver = NOOP_OBSERVER,
    authorize: ThreadAuthorizer | None = None,
) -> func.HttpResponse:
    """Handle an invoke request against an async graph via ``ainvoke``.

    Mirrors :func:`handle_invoke` exactly (validation, thread-lock, error, and
    response semantics) but awaits ``reg.graph.ainvoke`` and offloads the sync
    thread-lock calls to a worker thread so a blocking lock backend (e.g. the
    Azure Blob lease) never stalls the event loop.
    """
    has_cp = has_checkpointer(reg.graph)
    ctx = new_run_context(
        reg.name,
        "invoke",
        has_checkpointer=has_cp,
        lock_backend=type(thread_lock).__name__,
        run_id=request_id_from_headers(req.headers),
    )
    request_model: type[InvokeRequest | NativeJsonInvokeRequest] = (
        NativeJsonInvokeRequest if getattr(reg, "native_json", False) else InvokeRequest
    )
    parsed = _parse_native_request(
        req,
        request_model,
        has_checkpointer=has_cp and getattr(reg.graph, "checkpointer", None) is not False,
        allowed_configurable_keys=getattr(reg, "allowed_configurable_keys", frozenset()),
        graph=reg.graph,
        max_request_body_bytes=max_request_body_bytes,
        max_input_depth=max_input_depth,
        max_input_nodes=max_input_nodes,
    )
    if isinstance(parsed, func.HttpResponse):
        return _reject(observer, ctx, "invalid_request", parsed)
    request = parsed

    config, thread_id, cfg_err = plan_run_config(request.config, reg.graph)
    if cfg_err:
        return _reject(observer, ctx, "invalid_config", _error_response(400, cfg_err))
    ctx = dataclasses.replace(ctx, thread_id=thread_id)
    authorization = AuthorizationContext(AuthorizationAction.RUN, reg.name, thread_id, req)
    status = await native_authorization_status_async(authorize, authorization)
    if denial := _authorization_rejection(status, observer, ctx):
        return denial
    method = reg.graph.ainvoke
    version_kwargs, version_err = negotiate_version(method, request.version, reg.name)
    if version_err:
        return _reject(
            observer,
            ctx,
            "unsupported_version",
            _error_response(VERSION_UNSUPPORTED_STATUS, version_err),
        )
    context_kwargs = await prepare_context_async(
        method, getattr(reg, "context_factory", None), authorization
    )
    if isinstance(context_kwargs, Rejection):
        return _reject(observer, ctx, "runtime_context_failed", _error_response(*context_kwargs))
    lock_thread_id = thread_id if has_cp else None
    release_errors: list[Exception] = []
    execution_error: BaseException | None = None
    run_started: list[bool] = []
    async with AsyncExitStack() as lock_stack:
        # Pushed first, so it runs after the lock release and still sees a cancellation that
        # lands during release.
        lock_stack.push_async_exit(
            partial(_report_cancelled_exit, observer, ctx, context_kwargs, run_started)
        )
        try:
            lock_token = await lock_stack.enter_async_context(
                async_thread_lock(
                    thread_lock,
                    reg.name,
                    lock_thread_id,
                    on_release_error=_release_failure_recorder(
                        reg.name, release_errors, redact_errors="context" in context_kwargs
                    ),
                )
            )
        except Exception as exc:
            return _lock_acquire_failed(
                observer, ctx, reg.name, exc, redact_errors="context" in context_kwargs
            )
        if lock_thread_id is not None and lock_token is None:
            return _reject(
                observer,
                ctx,
                "lock_contention",
                _error_response(
                    409, f"Thread {thread_id!r} is currently in use by another request"
                ),
            )
        safe_observer_call(observer, "on_run_started", ctx)
        run_started.append(True)
        try:
            run_config, guard = guard_run_config(
                thread_lock, reg.name, lock_thread_id, lock_token, config
            )
            if request.command is not None:
                check_ownership_guard(guard)
            result = await method(
                decode_invoke_input(request), config=run_config, **version_kwargs, **context_kwargs
            )
            check_ownership_guard(guard)
            output = (
                result
                if getattr(reg, "native_json", False) and not dataclasses.is_dataclass(result)
                else _serialize_graph_output(result, redact_errors="context" in context_kwargs)
            )
            body = dumps_native_invoke(
                {"output": output},
                allow_nan=False,
                dataclass_prompts=getattr(reg, "native_json", False),
            )
        except Exception as exc:
            error = safe_execution_error(exc, context_kwargs, resume=request.command is not None)
            logger.error(
                "Graph %s ainvoke failed",
                reg.name,
                exc_info=(type(error), error, error.__traceback__),
            )
            execution_error = error
        except asyncio.CancelledError as exc:
            cancellation = safe_execution_error(
                exc, context_kwargs, resume=request.command is not None
            )
            raise cancellation from None

    if execution_error is not None:
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), execution_error)
        return _error_response(500, "Graph execution failed", ctx.run_id)
    if release_errors:
        # The graph finished, but its result is not handed out as a success: the lock state is
        # unknown and the run's effects may already have happened.
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), release_errors[0])
        return _error_response(500, _LOCK_RELEASE_FAILED_DETAIL, ctx.run_id)

    safe_observer_call(observer, "on_run_completed", finish_context(ctx))
    return func.HttpResponse(
        body=body,
        mimetype="application/json",
        status_code=200,
        headers={"X-Request-ID": ctx.run_id},
    )


# ------------------------------------------------------------------
# Async stream handler
# ------------------------------------------------------------------


async def handle_stream_async(
    req: func.HttpRequest,
    reg: Any,
    *,
    thread_lock: ThreadLock,
    max_stream_response_bytes: int,
    max_request_body_bytes: int,
    max_input_depth: int,
    max_input_nodes: int,
    observer: RunObserver = NOOP_OBSERVER,
    authorize: ThreadAuthorizer | None = None,
) -> func.HttpResponse:
    """Handle a streaming request against an async graph via ``astream``.

    Async counterpart of :func:`handle_stream`: returns the same **buffered**
    SSE response (issue #378) built by consuming ``reg.graph.astream`` with
    ``async for``. The byte-size cap is enforced mid-stream, and the thread
    lock is released in ``finally`` even when the async generator raises.
    """
    has_cp = has_checkpointer(reg.graph)
    ctx = new_run_context(
        reg.name,
        "stream",
        has_checkpointer=has_cp,
        lock_backend=type(thread_lock).__name__,
        run_id=request_id_from_headers(req.headers),
    )
    if not reg.stream_enabled:
        return _reject(
            observer,
            ctx,
            "streaming_unsupported",
            _error_response(501, f"Graph {reg.name!r} is configured as invoke-only"),
        )

    if not isinstance(reg.graph, AsyncStreamableGraph):
        return _reject(
            observer,
            ctx,
            "streaming_unsupported",
            _error_response(501, f"Graph {reg.name!r} does not support streaming"),
        )

    request_model: type[StreamRequest | NativeJsonStreamRequest] = (
        NativeJsonStreamRequest if getattr(reg, "native_json", False) else StreamRequest
    )
    parsed = _parse_native_request(
        req,
        request_model,
        has_checkpointer=has_cp and getattr(reg.graph, "checkpointer", None) is not False,
        allowed_configurable_keys=getattr(reg, "allowed_configurable_keys", frozenset()),
        graph=reg.graph,
        max_request_body_bytes=max_request_body_bytes,
        max_input_depth=max_input_depth,
        max_input_nodes=max_input_nodes,
    )
    if isinstance(parsed, func.HttpResponse):
        return _reject(observer, ctx, "invalid_request", parsed)
    request = parsed

    config, thread_id, cfg_err = plan_run_config(request.config, reg.graph)
    if cfg_err:
        return _reject(observer, ctx, "invalid_config", _error_response(400, cfg_err))
    ctx = dataclasses.replace(ctx, thread_id=thread_id)
    authorization = AuthorizationContext(AuthorizationAction.RUN, reg.name, thread_id, req)
    status = await native_authorization_status_async(authorize, authorization)
    if denial := _authorization_rejection(status, observer, ctx):
        return denial
    method = getattr(reg.graph, "astream")
    stream_plan = prepare_stream_kwargs(
        method, request, reg.name, has_context=getattr(reg, "context_factory", None) is not None
    )
    version_kwargs, stream_error_detail = stream_plan.kwargs, stream_plan.error
    if stream_error_detail:
        return _reject(
            observer,
            ctx,
            stream_error_detail.reason,
            _error_response(422, stream_error_detail.detail),
        )
    ctx = dataclasses.replace(
        ctx,
        stream_mode=tuple(dict.fromkeys(request.stream_mode))
        if isinstance(request.stream_mode, list)
        else request.stream_mode,
    )
    context_kwargs = await prepare_context_async(
        method, getattr(reg, "context_factory", None), authorization
    )
    if isinstance(context_kwargs, Rejection):
        return _reject(observer, ctx, "runtime_context_failed", _error_response(*context_kwargs))
    lock_thread_id = thread_id if has_cp else None
    release_errors: list[Exception] = []
    run_started: list[bool] = []
    async with AsyncExitStack() as lock_stack:
        # Pushed first, so it runs after the lock release and still sees a cancellation that
        # lands during release.
        lock_stack.push_async_exit(
            partial(_report_cancelled_exit, observer, ctx, context_kwargs, run_started)
        )
        try:
            lock_token = await lock_stack.enter_async_context(
                async_thread_lock(
                    thread_lock,
                    reg.name,
                    lock_thread_id,
                    on_release_error=_release_failure_recorder(
                        reg.name, release_errors, redact_errors="context" in context_kwargs
                    ),
                )
            )
        except Exception as exc:
            return _lock_acquire_failed(
                observer, ctx, reg.name, exc, redact_errors="context" in context_kwargs
            )
        if lock_thread_id is not None and lock_token is None:
            return _reject(
                observer,
                ctx,
                "lock_contention",
                _error_response(
                    409, f"Thread {thread_id!r} is currently in use by another request"
                ),
            )

        chunks: list[str] = []
        buffered_bytes = 0

        def _append_chunk(chunk: str) -> bool:
            nonlocal buffered_bytes
            chunk_bytes = len(chunk.encode())
            if buffered_bytes + chunk_bytes > max_stream_response_bytes:
                error_payload = json.dumps(
                    {
                        "error": (
                            "stream response exceeded max buffered size "
                            f"({max_stream_response_bytes} bytes)"
                        ),
                        "request_id": ctx.run_id,
                    }
                )
                chunks.append(f"event: error\ndata: {error_payload}\n\n")
                return False
            chunks.append(chunk)
            buffered_bytes += chunk_bytes
            return True

        stream_error: BaseException | None = None
        safe_observer_call(observer, "on_run_started", ctx)
        run_started.append(True)
        agen = None
        primary_error: BaseException | None = None
        try:
            try:
                run_config, guard = guard_run_config(
                    thread_lock, reg.name, lock_thread_id, lock_token, config
                )
                if request.command is not None:
                    check_ownership_guard(guard)
                agen = method(
                    decode_invoke_input(request),
                    config=run_config,
                    **version_kwargs,
                    **context_kwargs,
                )
                async for event in agen:
                    serialized = dumps_native_stream(
                        event,
                        structural=stream_plan.structural,
                        native_json=getattr(reg, "native_json", False),
                    )
                    if not _append_chunk(f"event: data\ndata: {serialized}\n\n"):
                        stream_error = RuntimeError("stream response exceeded max buffered size")
                        break
            except BaseException as exc:
                primary_error = exc
                raise
            finally:
                if agen is not None:
                    try:
                        await _aclose_async_iterator(agen)
                    except Exception as exc:
                        if primary_error is None:
                            raise
                        logger.error(
                            "Graph iterator cleanup failed (%s); preserving primary error",
                            type(exc).__name__,
                        )
            if stream_error is None:
                check_ownership_guard(guard)
        except (asyncio.CancelledError, GeneratorExit) as exc:
            cancellation = safe_execution_error(
                exc, context_kwargs, resume=request.command is not None
            )
            raise cancellation from None
        except Exception as exc:
            error = safe_execution_error(exc, context_kwargs, resume=request.command is not None)
            logger.error(
                "Graph %s astream failed",
                reg.name,
                exc_info=(type(error), error, error.__traceback__),
            )
            if stream_error is None:
                stream_error = error
                error_payload = json.dumps(
                    {"error": "stream processing failed", "request_id": ctx.run_id}
                )
                # Bounded terminal-frame allowance: see handle_stream.
                chunks.append(f"event: error\ndata: {error_payload}\n\n")

    if release_errors and stream_error is None:
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), release_errors[0])
        return _error_response(500, _LOCK_RELEASE_FAILED_DETAIL, ctx.run_id)

    chunks.append("event: end\ndata: {}\n\n")

    if stream_error is not None:
        safe_observer_call(observer, "on_run_failed", finish_context(ctx), stream_error)
    else:
        safe_observer_call(observer, "on_run_completed", finish_context(ctx))

    return func.HttpResponse(
        body="".join(chunks),
        mimetype="text/event-stream",
        status_code=200,
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Request-ID": ctx.run_id,
        },
    )


# ------------------------------------------------------------------
# State handler
# ------------------------------------------------------------------


def handle_state(
    req: func.HttpRequest,
    reg: Any,
    authorize: ThreadAuthorizer | None = None,
) -> func.HttpResponse:
    """Handle a GET request for thread state."""
    if not isinstance(reg.graph, StatefulGraph):
        return _error_response(409, f"Graph {reg.name!r} does not support state retrieval")

    thread_id = req.route_params.get("thread_id")
    if not thread_id:
        return _error_response(400, "Missing thread_id in URL path")
    tid_err = validate_thread_id(thread_id)
    if tid_err:
        return _error_response(400, tid_err)
    status = authorization_status(
        authorize,
        AuthorizationContext(AuthorizationAction.STATE_READ, reg.name, thread_id, req),
    )
    if status is not None:
        return _error_response(status, "Access denied")

    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}

    try:
        snapshot = reg.graph.get_state(config)
    except (KeyError, ValueError):
        logger.warning("Graph %s: thread %s not found", reg.name, thread_id)
        return _error_response(404, f"Thread {thread_id!r} not found")
    except Exception:
        logger.exception("Graph %s get_state failed for thread %s", reg.name, thread_id)
        return _error_response(500, "Internal error while retrieving thread state")

    values = (
        snapshot.values
        if getattr(reg, "native_json", False) or isinstance(snapshot.values, dict)
        else {}
    )
    next_nodes: list[str] = list(snapshot.next) if hasattr(snapshot, "next") else []
    metadata = (
        dict(snapshot.metadata) if hasattr(snapshot, "metadata") and snapshot.metadata else None
    )

    return _state_response(
        values, next_nodes, metadata, native_json=getattr(reg, "native_json", False)
    )


async def handle_state_async(
    req: func.HttpRequest,
    reg: Any,
    authorize: ThreadAuthorizer | None = None,
) -> func.HttpResponse:
    if not isinstance(reg.graph, AsyncStatefulGraph):
        return _error_response(409, f"Graph {reg.name!r} does not support state retrieval")

    thread_id = req.route_params.get("thread_id")
    if not thread_id:
        return _error_response(400, "Missing thread_id in URL path")
    tid_err = validate_thread_id(thread_id)
    if tid_err:
        return _error_response(400, tid_err)
    status = await authorization_status_async(
        authorize,
        AuthorizationContext(AuthorizationAction.STATE_READ, reg.name, thread_id, req),
    )
    if status is not None:
        return _error_response(status, "Access denied")

    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    try:
        snapshot = await reg.graph.aget_state(config)
    except (KeyError, ValueError):
        logger.warning("Graph %s: thread %s not found", reg.name, thread_id)
        return _error_response(404, f"Thread {thread_id!r} not found")
    except Exception:
        logger.exception("Graph %s aget_state failed for thread %s", reg.name, thread_id)
        return _error_response(500, "Internal error while retrieving thread state")

    values = (
        snapshot.values
        if getattr(reg, "native_json", False) or isinstance(snapshot.values, dict)
        else {}
    )
    next_nodes: list[str] = list(snapshot.next) if hasattr(snapshot, "next") else []
    metadata = (
        dict(snapshot.metadata) if hasattr(snapshot, "metadata") and snapshot.metadata else None
    )
    return _state_response(
        values, next_nodes, metadata, native_json=getattr(reg, "native_json", False)
    )


def _state_response(
    values: JsonValue | dict[str, Any],
    next_nodes: list[str],
    metadata: dict[str, Any] | None,
    *,
    native_json: bool = False,
) -> func.HttpResponse:
    try:
        response: BaseModel
        if native_json:
            response = NativeJsonStateResponse(values=values, next=next_nodes, metadata=metadata)
        else:
            response = StateResponse(
                values=values if isinstance(values, dict) else {},
                next=next_nodes,
                metadata=metadata,
            )
        body = dumps(response.model_dump(), allow_nan=False)
    except (TypeError, ValueError):
        logger.exception("Thread state could not be serialized as JSON")
        return _error_response(500, "Thread state could not be serialized as JSON")
    return func.HttpResponse(body=body, mimetype="application/json", status_code=200)
