from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
import json
import logging
import os
from typing import Any
import warnings

import azure.functions as func
from pydantic import BaseModel, ValidationError

from azure_functions_langgraph._execution_plan import method_accepts_kwarg
from azure_functions_langgraph._validation import (
    ValidationErrorDetail,
    sanitized_validation_errors,
    validate_body_size,
    validate_graph_name,
    validate_input_structure,
    validate_thread_id,
)
from azure_functions_langgraph.authorization import (
    AuthorizationAction,
    AuthorizationContext,
    ThreadAuthorizer,
    authorization_status,
)
from azure_functions_langgraph.locks import ThreadLock
from azure_functions_langgraph.observability import (
    NOOP_OBSERVER,
    RunContext,
    RunObserver,
    finish_context,
    safe_observer_call,
)
from azure_functions_langgraph.platform._sse import (
    format_data_event,
    format_end_event,
    format_error_event,
    format_metadata_event,
)
from azure_functions_langgraph.platform.contracts import (
    Assistant,
    Checkpoint,
    RunCreate,
    Thread,
    ThreadState,
)
from azure_functions_langgraph.platform.stores import MetadataMergeProvider, ThreadStore
from azure_functions_langgraph.protocols import CloneableGraph

logger = logging.getLogger(__name__)

_STREAM_MODES = frozenset(
    {"values", "updates", "checkpoints", "tasks", "debug", "messages", "custom"}
)

_PLATFORM_STRICT_ENV = "AZFUNC_LANGGRAPH_PLATFORM_STRICT"


def _platform_strict_enabled() -> bool:
    """Return ``True`` when the opt-in platform strict mode is enabled.

    Controlled by the ``AZFUNC_LANGGRAPH_PLATFORM_STRICT`` environment variable.
    Any value other than unset/empty/``0``/``false``/``no`` (case-insensitive)
    enables strict mode, in which truly-unknown request fields are rejected with
    a ``400`` instead of being warned-about and dropped.
    """
    raw = os.environ.get(_PLATFORM_STRICT_ENV, "")
    return raw.strip().lower() not in ("", "0", "false", "no")


def _unknown_request_fields(model_cls: type[BaseModel], body: Any) -> list[str]:
    """Return body keys not declared (by name or alias) on *model_cls*.

    Known-but-unsupported fields (e.g. ``interrupt_before``) are declared on the
    models and rejected separately with ``501``; only *truly-unknown* fields are
    reported here. Non-dict bodies carry no nameable extras, so return ``[]``.
    """
    if not isinstance(body, dict):
        return []
    allowed: set[str] = set()
    for name, field in model_cls.model_fields.items():
        allowed.add(name)
        if field.alias is not None:
            allowed.add(field.alias)
    return sorted(key for key in body if key not in allowed)


def _check_unknown_platform_fields(
    model_cls: type[BaseModel], body: Any, *, stacklevel: int = 2
) -> func.HttpResponse | None:
    """Observe or reject truly-unknown fields on a platform request body.

    Default behaviour preserves ``extra="ignore"`` forward-compatibility: unknown
    fields are logged and surfaced as a :class:`UserWarning`, then dropped. When
    :func:`_platform_strict_enabled` is set, unknown fields become a ``400``
    instead. Returns an error :class:`~azure.functions.HttpResponse` only in
    strict mode; otherwise ``None`` so the caller proceeds normally.
    """
    unknown = _unknown_request_fields(model_cls, body)
    if not unknown:
        return None
    joined = ", ".join(unknown)
    if _platform_strict_enabled():
        return _platform_error(
            400,
            f"Unknown request field(s) rejected in strict mode: {joined}. "
            f"Unset {_PLATFORM_STRICT_ENV} to ignore unknown fields instead.",
        )
    message = (
        f"{model_cls.__name__} request received unknown field(s) [{joined}] "
        f"that are not part of the supported wire contract; they were ignored. "
        f"Set {_PLATFORM_STRICT_ENV}=1 to reject unknown fields instead."
    )
    logger.warning(message)
    warnings.warn(message, UserWarning, stacklevel=stacklevel)
    return None


def _platform_error(
    status_code: int,
    detail: str | list[ValidationErrorDetail],
    request_id: str | None = None,
) -> func.HttpResponse:
    """Return a JSON error matching LangGraph Platform conventions."""
    body = json.dumps({"detail": detail, **({"request_id": request_id} if request_id else {})})
    return func.HttpResponse(
        body=body,
        mimetype="application/json",
        status_code=status_code,
        headers={"X-Request-ID": request_id} if request_id is not None else None,
    )


def _json_ok(body: str) -> func.HttpResponse:
    return func.HttpResponse(body=body, mimetype="application/json", status_code=200)


def _merge_thread_metadata(
    store: ThreadStore,
    thread_id: str,
    current: Mapping[str, Any] | None,
    patch: Mapping[str, Any],
) -> Thread:
    """Merge ``patch`` into a thread's metadata and return the updated thread.

    A store with the optional ``merge_metadata`` capability merges against the metadata as it
    stands when the write is applied, so a key another request added in the meantime survives.
    For any other store this is the long-standing read, merge, ``update`` sequence over
    ``current`` (the metadata the caller read earlier): it keeps working, but the whole map is
    replaced, so a concurrent writer's new keys can be lost. Raises ``KeyError`` when the thread
    does not exist.
    """
    if isinstance(store, MetadataMergeProvider):
        return store.merge_metadata(thread_id, patch)
    return store.update(thread_id, metadata={**(current or {}), **patch})


def _build_sse_response(chunks: list[str]) -> func.HttpResponse:
    """Build the buffered SSE ``HttpResponse`` shared by all streaming routes.

    Every platform streaming exit path emits the same ``text/event-stream``
    response with identical headers. No ``Content-Location`` is set because the
    Platform router registers no GET route for a run resource.
    """
    return func.HttpResponse(
        body="".join(chunks),
        mimetype="text/event-stream",
        status_code=200,
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def _normalize_stream_mode(
    raw_mode: Any,
) -> tuple[Any, func.HttpResponse | None]:
    """Normalize a ``RunCreate.stream_mode`` value to a single mode.

    Returns ``(stream_mode, None)`` on success. A one-element list collapses to
    its single element, an empty list defaults to ``"values"``, and a
    multi-element list returns ``(None, 501_response)`` since multi-stream-mode
    is unsupported. Non-list values pass through unchanged.
    """
    if isinstance(raw_mode, list):
        if len(raw_mode) == 1:
            raw_mode = raw_mode[0]
        elif len(raw_mode) == 0:
            return "values", None
        else:
            return None, _platform_error(
                501,
                "Multi-stream-mode is not supported in this release. "
                "Provide a single stream_mode string or a one-element list.",
            )
    if raw_mode is None:
        return None, None
    if not isinstance(raw_mode, str) or raw_mode not in _STREAM_MODES:
        return None, _platform_error(400, "stream_mode must be a supported LangGraph stream mode")
    return raw_mode, None


def _buffer_run_stream(
    deps: PlatformRouteDeps,
    ctx: RunContext,
    open_stream: Callable[[], Iterable[Any]],
    stream_mode: Any,
    chunks: list[str],
) -> bool:
    """Buffer one run's SSE events into *chunks*, enforcing the buffered size cap.

    Emits the metadata event and ``on_run_started``. Returns ``True`` when the
    stream completed (the caller appends the end event). On overflow the
    standard error + end events are appended, ``on_run_failed`` is reported and
    ``False`` is returned so the caller can release locks and emit the response.
    """
    max_bytes = deps.max_stream_response_bytes
    meta_chunk = format_metadata_event(ctx.run_id)
    chunks.append(meta_chunk)
    buffered_bytes = len(meta_chunk.encode())
    safe_observer_call(deps.observer, "on_run_started", ctx)

    def overflowed(chunk_bytes: int) -> bool:
        if buffered_bytes + chunk_bytes <= max_bytes:
            return False
        chunks.append(
            format_error_event(f"stream response exceeded max buffered size ({max_bytes} bytes)")
        )
        chunks.append(format_end_event())
        safe_observer_call(
            deps.observer,
            "on_run_failed",
            finish_context(ctx),
            RuntimeError("stream response exceeded max buffered size"),
        )
        return True

    if overflowed(0):
        return False
    for event in open_stream():
        chunk = format_data_event(stream_mode, event)
        if overflowed(len(chunk.encode())):
            return False
        chunks.append(chunk)
        buffered_bytes += len(chunk.encode())
    return True


_UNSUPPORTED_FIELDS: dict[str, str] = {
    "interrupt_before": "Interrupt-before is not supported in this release.",
    "interrupt_after": "Interrupt-after is not supported in this release.",
    "webhook": "Webhook callbacks are not supported in this release.",
    "on_completion": "on_completion callbacks are not supported in this release.",
    "after_seconds": "Delayed runs are not supported in this release.",
    "if_not_exists": "if_not_exists is not supported in this release.",
    "checkpoint_id": "Checkpoint resumption is not supported in this release.",
    "command": "Command-based resumption is not supported in this release.",
    "feedback_keys": "Feedback keys are not supported in this release.",
}

_UNSUPPORTED_THREAD_FILTER_FIELDS: set[str] = {
    "values",
    "ids",
    "sort_by",
    "sort_order",
    "select",
    "extract",
}


def _preflight_run_create(run: RunCreate) -> func.HttpResponse | None:
    """Return a 501 response if *run* uses unsupported features, else ``None``."""
    for field_name, message in _UNSUPPORTED_FIELDS.items():
        value = getattr(run, field_name, None)
        if value is not None:
            return _platform_error(501, message)
    if run.multitask_strategy is not None and run.multitask_strategy != "reject":
        return _platform_error(
            501,
            f"Multitask strategy {run.multitask_strategy!r} is not supported; "
            f"only 'reject' is available.",
        )
    return None


def _get_threadless_graph(graph: Any) -> Any | None:
    """Return a checkpoint-disabled clone of *graph* for threadless execution.

    If the graph has a checkpointer, we clone it with ``checkpointer=None``
    so that threadless runs never persist orphaned state.  If the graph has
    no checkpointer, return it as-is.

    The graph must satisfy the :class:`CloneableGraph` protocol (i.e. have a
    ``copy(*, update)`` method).  If it does not, or ``copy()`` raises, return
    ``None`` — threadless runs are not safe for this graph.

    Deliberately **not cached per registration** (#861). A cached clone would
    freeze whatever the graph looked like at registration, but registrations
    hold the caller's live graph object and ``copy()`` is delegated to that
    object, so a per-request clone observes later mutation/re-registration while
    a cache would silently serve stale state. Immutability of the copy, the
    absence of request-specific state and an invalidation hook on
    re-registration cannot be established for an arbitrary ``CloneableGraph``,
    so the clone stays per-request (it is a shallow, cheap ``copy``; the source
    graph is never mutated). See ``tests/test_threadless_graph_clone.py``.
    """
    checkpointer = getattr(graph, "checkpointer", None)
    if checkpointer is None:
        return graph  # No checkpointer - safe as-is
    # Has checkpointer - try to disable it
    if not isinstance(graph, CloneableGraph):
        logger.warning(
            "Graph has checkpointer but does not satisfy CloneableGraph protocol; "
            "threadless runs unavailable"
        )
        return None
    try:
        return graph.copy(update={"checkpointer": None})
    except Exception:
        logger.warning(
            "Failed to clone graph with checkpointer disabled",
            exc_info=True,
        )
        return None


def _parse_run_create(
    req: func.HttpRequest,
    deps: PlatformRouteDeps,
    *,
    require_dict_body: bool,
) -> RunCreate | func.HttpResponse:
    """Parse and validate the shared RunCreate request preamble.

    Covers the body-size guard, JSON parse, optional dict-shape guard, model
    validation, assistant-name validation, and unsupported-feature preflight
    shared by every ``runs/*`` route. Returns the parsed ``RunCreate`` on
    success or an ``HttpResponse`` on the first failing check, preserving the
    exact status-code precedence of the inlined handlers.

    Deliberately Platform-specific (not routed through ``_execution_plan``): the
    ``{"detail": ...}`` error shape, 422 for model-validation failures (native
    uses 400), 501 for known-but-unsupported fields, and the
    warn-and-ignore / strict unknown-field policy are part of the LangGraph
    Platform wire contract that native routes do not share (#861).
    """
    raw_body = req.get_body()
    size_err = validate_body_size(raw_body, deps.max_request_body_bytes)
    if size_err:
        return _platform_error(413, size_err)

    try:
        body = req.get_json()
    except ValueError:
        return _platform_error(400, "Invalid JSON body")

    if require_dict_body and not isinstance(body, dict):
        return _platform_error(400, "Request body must be a JSON object")

    unknown_err = _check_unknown_platform_fields(RunCreate, body)
    if unknown_err is not None:
        return unknown_err

    try:
        run_req = RunCreate.model_validate(body)
    except ValidationError as exc:
        details = sanitized_validation_errors(exc)
        logger.debug("Platform run request validation failed: %s", details)
        return _platform_error(422, details)

    name_err = validate_graph_name(run_req.assistant_id)
    if name_err:
        return _platform_error(400, name_err)

    preflight = _preflight_run_create(run_req)
    if preflight is not None:
        return preflight

    return run_req


def _validate_run_io_structure(
    run_req: RunCreate,
    deps: PlatformRouteDeps,
) -> func.HttpResponse | None:
    """Validate the ``input``/``config``/``context``/``metadata`` structure
    depth/breadth limits.

    Uses the shared ``validate_input_structure`` limits, but stays
    Platform-specific: it also bounds ``context``/``metadata``, the
    ``configurable`` message says "object or null" (``null`` is admitted), and
    there is no ``allowed_configurable_keys`` policy (native-only) (#861).
    """
    if run_req.input:
        input_err = validate_input_structure(
            run_req.input,
            max_depth=deps.max_input_depth,
            max_nodes=deps.max_input_nodes,
        )
        if input_err:
            return _platform_error(400, input_err)
    if run_req.config:
        config_err = validate_input_structure(
            run_req.config,
            max_depth=deps.max_input_depth,
            max_nodes=deps.max_input_nodes,
        )
        if config_err:
            return _platform_error(400, config_err)
        configurable = run_req.config.get("configurable")
        if configurable is not None and not isinstance(configurable, dict):
            return _platform_error(400, "config.configurable must be a JSON object or null")
    if run_req.context:
        context_err = validate_input_structure(
            run_req.context,
            max_depth=deps.max_input_depth,
            max_nodes=deps.max_input_nodes,
        )
        if context_err:
            return _platform_error(400, context_err)
    if run_req.metadata:
        metadata_err = validate_input_structure(
            run_req.metadata,
            max_depth=deps.max_input_depth,
            max_nodes=deps.max_input_nodes,
        )
        if metadata_err:
            return _platform_error(400, metadata_err)
    return None


def _authorize_run_graph(
    run_req: RunCreate,
    deps: PlatformRouteDeps,
    req: func.HttpRequest,
    thread_id: str | None = None,
) -> Any:
    """Resolve the assistant registration and authorize it graph-aware (#854).

    Authorization runs with the resolved registration name so ``authorize``
    callbacks see the actual graph. Threaded routes call this *before* any
    thread lookup so a graph-level denial cannot reveal thread existence.

    Returns the registration, or an ``HttpResponse`` (404 unknown assistant,
    401/403 denied).
    """
    reg = deps.registrations.get(run_req.assistant_id)
    if reg is None:
        return _platform_error(404, f"Assistant {run_req.assistant_id!r} not found")
    status = authorization_status(
        deps.authorize,
        AuthorizationContext(AuthorizationAction.RUN, reg.name, thread_id, req),
    )
    if status is not None:
        return _platform_error(status, "Access denied")
    return reg


def _resolve_run_graph(
    run_req: RunCreate,
    deps: PlatformRouteDeps,
    req: func.HttpRequest,
    thread_id: str | None = None,
) -> Any:
    """Authorize the assistant's graph and validate its run I/O structure.

    Returns the registration on success, or an ``HttpResponse`` when the
    assistant is unknown (404), access is denied, or the input/config structure is invalid (400).
    """
    reg = _authorize_run_graph(run_req, deps, req, thread_id)
    if isinstance(reg, func.HttpResponse):
        return reg
    io_err = _validate_run_io_structure(run_req, deps)
    if io_err is not None:
        return io_err
    return reg


def _build_threaded_config(run_req: RunCreate, thread_id: str) -> dict[str, Any]:
    """Build the run config for a thread-scoped run, pinning ``thread_id``."""
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    if run_req.config:
        user_config = dict(run_req.config)
        # An explicit `"configurable": null` passes validation (treated as
        # absent, matching the native route's _extract_thread_id policy) but
        # .pop()'s default only applies when the key is missing entirely, not
        # when it is present with a None value -- normalize here so callers
        # never see None (#648).
        user_configurable = user_config.pop("configurable", {}) or {}
        config["configurable"].update(user_configurable)
        config["configurable"]["thread_id"] = thread_id
        config.update(user_config)
    return config


def _build_threadless_config(
    run_req: RunCreate,
) -> dict[str, Any] | func.HttpResponse:
    """Build the run config for a threadless run, rejecting any ``thread_id``.

    Returns ``(config, None)`` on success or ``(None, 422_response)`` when the
    caller supplied a ``thread_id`` (not permitted for threadless execution).

    Platform-specific: any non-null ``thread_id`` is a 422 because threadless
    runs are ephemeral by contract, whereas native routes accept a thread id on a
    checkpointer-free graph and route it through ``extract_thread_id`` (#861).
    """
    config: dict[str, Any] = {}
    if run_req.config:
        user_config = dict(run_req.config)
        user_configurable = user_config.pop("configurable", {}) or {}
        config["configurable"] = user_configurable
        config.update(user_config)
    if config.get("configurable", {}).get("thread_id") is not None:
        return _platform_error(422, "thread_id is not allowed on threadless runs")
    return config


def _method_accepts_context(method: Any) -> bool:
    """Return ``True`` if *method* accepts a ``context`` keyword argument.

    Delegates the signature probe to the shared
    :func:`~azure_functions_langgraph._execution_plan.method_accepts_kwarg`
    (same rule as native ``version``: an explicit parameter or ``**kwargs``;
    ``False`` when the signature cannot be introspected).
    """
    return method_accepts_kwarg(method, "context")


def _resolve_context_kwarg(
    method: Any, context: dict[str, Any] | None, graph_name: str
) -> dict[str, dict[str, Any]] | func.HttpResponse:
    """Resolve the caller's ``RunCreate.context`` into forwardable kwargs.

    Returns ``{}`` when no context was supplied, ``{"context": context}`` when
    the target method accepts it, or a ``422`` error when the caller supplied
    a context but the graph method has no ``context``/``**kwargs`` parameter
    to receive it -- an unsupported request must be rejected, not silently
    dropped.

    Platform's analog of native ``version`` negotiation: the capability probe is
    the shared ``method_accepts_kwarg``, but the request field (``context``), the
    ``{"detail": ...}`` 422 message and the forwarding rule are Platform-specific.
    """
    if context is None:
        return {}
    if not _method_accepts_context(method):
        return _platform_error(
            422,
            f"Graph {graph_name!r} does not accept a 'context' argument",
        )
    return {"context": context}


def _read_json_body(
    req: func.HttpRequest,
    deps: PlatformRouteDeps,
    *,
    require_dict: bool,
    allow_empty: bool,
) -> Any:
    """Read and size-guard a request body, returning parsed JSON or an error.

    Shared by the ``threads`` routes. Returns the decoded body on success, or a
    ``func.HttpResponse`` error (400) on an oversized body, invalid JSON, or —
    when *require_dict* — a non-object body. When *allow_empty* is set an empty
    request body decodes to ``{}`` instead of being parsed.
    """
    raw = req.get_body()
    size_err = validate_body_size(raw, deps.max_request_body_bytes)
    if size_err:
        return _platform_error(413, size_err)
    if allow_empty and not (raw and raw.strip() != b""):
        return {}
    try:
        body = req.get_json()
    except ValueError:
        return _platform_error(400, "Invalid JSON body")
    if require_dict and not isinstance(body, dict):
        return _platform_error(400, "Request body must be a JSON object")
    return body


def _resolve_thread_graph(
    deps: PlatformRouteDeps,
    thread_id: str,
    *,
    protocol: type,
    capability: str,
) -> Any:
    """Resolve the graph bound to *thread_id*, enforcing capability support.

    Returns the graph on success, or a ``func.HttpResponse`` error when the
    thread is missing (404), unbound (409), its assistant is unknown (404), or
    the graph does not satisfy *protocol* (409, ``does not support {capability}``).
    """
    thread = deps.thread_store.get(thread_id)
    if thread is None:
        return _platform_error(404, f"Thread {thread_id!r} not found")
    if thread.assistant_id is None:
        return _platform_error(
            409,
            f"Thread {thread_id!r} is not bound to any assistant. "
            f"Run a graph on this thread first.",
        )
    reg = deps.registrations.get(thread.assistant_id)
    if reg is None:
        return _platform_error(
            404,
            f"Assistant {thread.assistant_id!r} not found for thread {thread_id!r}",
        )
    graph = reg.graph
    if not isinstance(graph, protocol):
        return _platform_error(
            409,
            f"Graph {thread.assistant_id!r} does not support {capability}",
        )
    return graph


def _build_checkpoint_config(
    thread_id: str,
    checkpoint: dict[str, Any] | None,
    *,
    fallback_checkpoint_id: str | None = None,
) -> Any:
    """Build the ``config`` dict for a checkpoint-scoped thread operation.

    Shared by ``threads_state_update`` and ``threads_history``. Validates that a
    checkpoint-supplied ``thread_id`` matches the path (422 on mismatch) and
    carries over ``checkpoint_id`` / ``checkpoint_ns``. When no ``checkpoint`` is
    given, *fallback_checkpoint_id* (state-update only) is applied. Returns the
    config dict on success, or a ``func.HttpResponse`` on a thread_id mismatch.
    """
    configurable: dict[str, Any] = {"thread_id": thread_id}
    if checkpoint is not None:
        cp_thread_id = checkpoint.get("thread_id")
        if cp_thread_id is not None and cp_thread_id != thread_id:
            return _platform_error(
                422,
                f"Checkpoint thread_id {cp_thread_id!r} does not match "
                f"path thread_id {thread_id!r}",
            )
        cp_id = checkpoint.get("checkpoint_id")
        if cp_id is not None:
            configurable["checkpoint_id"] = cp_id
        cp_ns = checkpoint.get("checkpoint_ns")
        if cp_ns is not None:
            configurable["checkpoint_ns"] = cp_ns
    elif fallback_checkpoint_id is not None:
        configurable["checkpoint_id"] = fallback_checkpoint_id
    return {"configurable": configurable}


def _snapshot_to_thread_state(snapshot: Any, thread_id: str) -> ThreadState:
    """Convert a LangGraph ``StateSnapshot`` to the SDK ``ThreadState`` contract.

    Extracts ``checkpoint_id`` and ``checkpoint_ns`` from the snapshot's
    ``config["configurable"]`` when available, falling back to bare defaults.
    """
    values: dict[str, Any] | list[dict[str, Any]] = (
        snapshot.values if isinstance(snapshot.values, (dict, list)) else {}
    )
    next_nodes: list[str] = list(snapshot.next) if hasattr(snapshot, "next") else []
    metadata = (
        dict(snapshot.metadata)
        if hasattr(snapshot, "metadata") and snapshot.metadata is not None
        else None
    )

    # Extract checkpoint info from snapshot config when available
    snap_config = getattr(snapshot, "config", None) or {}
    snap_configurable = snap_config.get("configurable", {}) if isinstance(snap_config, dict) else {}
    checkpoint_id = snap_configurable.get("checkpoint_id")
    checkpoint_ns = snap_configurable.get("checkpoint_ns", "")

    # Parent checkpoint from parent_config
    parent_config = getattr(snapshot, "parent_config", None) or {}
    parent_configurable = (
        parent_config.get("configurable", {}) if isinstance(parent_config, dict) else {}
    )
    parent_checkpoint_id = parent_configurable.get("checkpoint_id")
    parent_checkpoint: Checkpoint | None = None
    if parent_checkpoint_id is not None:
        parent_checkpoint = Checkpoint(
            thread_id=thread_id,
            checkpoint_ns=parent_configurable.get("checkpoint_ns", ""),
            checkpoint_id=parent_checkpoint_id,
        )

    # created_at
    created_at_raw = getattr(snapshot, "created_at", None)
    created_at = str(created_at_raw) if created_at_raw is not None else None

    return ThreadState(
        values=values,
        next=next_nodes,
        checkpoint=Checkpoint(
            thread_id=thread_id,
            checkpoint_ns=checkpoint_ns,
            checkpoint_id=checkpoint_id,
        ),
        metadata=metadata,
        created_at=created_at,
        parent_checkpoint=parent_checkpoint,
        tasks=[],
        interrupts=[],
    )


class PlatformRouteDeps:
    """Holds all dependencies the platform routes need.

    Constructed by ``LangGraphApp._build_function_app()`` when
    ``platform_compat`` is enabled.
    """

    __slots__ = (
        "auth_level",
        "authorize",
        "max_input_depth",
        "max_input_nodes",
        "max_platform_result_limit",
        "max_request_body_bytes",
        "max_stream_response_bytes",
        "observer",
        "registrations",
        "thread_lock",
        "thread_store",
    )

    def __init__(
        self,
        *,
        registrations: dict[str, Any],
        thread_store: ThreadStore,
        thread_lock: ThreadLock,
        observer: RunObserver = NOOP_OBSERVER,
        auth_level: func.AuthLevel,
        max_stream_response_bytes: int,
        max_request_body_bytes: int = 1024 * 1024,
        max_input_depth: int = 32,
        max_input_nodes: int = 10_000,
        max_platform_result_limit: int = 100,
        authorize: ThreadAuthorizer | None = None,
    ) -> None:
        self.registrations = registrations
        self.thread_store = thread_store
        self.thread_lock = thread_lock
        self.observer = observer
        self.auth_level = auth_level
        self.max_stream_response_bytes = max_stream_response_bytes
        self.max_request_body_bytes = max_request_body_bytes
        self.max_input_depth = max_input_depth
        self.max_input_nodes = max_input_nodes
        self.max_platform_result_limit = max_platform_result_limit
        self.authorize = authorize

    def _authorize_request(
        self,
        req: func.HttpRequest,
        action: AuthorizationAction,
        thread_id: str | None = None,
    ) -> func.HttpResponse | None:
        status = authorization_status(
            self.authorize,
            AuthorizationContext(action, None, thread_id, req),
        )
        return _platform_error(status, "Access denied") if status is not None else None

    def _authorize_thread_request(
        self, req: func.HttpRequest, action: AuthorizationAction, thread_id: str
    ) -> func.HttpResponse | None:
        if response := self._authorize_request(req, action, thread_id):
            return response
        tid_err = validate_thread_id(thread_id)
        return _platform_error(400, tid_err) if tid_err else None


def _result_limit_error(limit: int, maximum: int) -> func.HttpResponse | None:
    if limit <= maximum:
        return None
    return _platform_error(422, [{"loc": ["limit"], "type": "less_than_equal"}])


# Module-level timestamp for stable assistant responses within a process.
# Re-computed only on import / process restart.
_PROCESS_START = datetime.now(UTC)


def _registration_to_assistant(name: str, reg: Any) -> Assistant:
    """Build an ``Assistant`` response from an internal ``_GraphRegistration``."""
    return Assistant(
        assistant_id=name,
        graph_id=name,
        config={},
        created_at=_PROCESS_START,
        metadata=None,
        version=1,
        name=name,
        description=getattr(reg, "description", None),
        updated_at=_PROCESS_START,
        context={},
    )
