"""Native stream capability admission, including transparent LangChain bindings."""

from __future__ import annotations

import ast
import inspect
from types import UnionType
from typing import Annotated, Any, ForwardRef, Literal, NamedTuple, Union, get_args, get_origin

from langchain_core.runnables.base import RunnableBindingBase
from langgraph.pregel import Pregel
from langgraph.types import StreamMode

from azure_functions_langgraph._native_json import NativeJsonStreamRequest
from azure_functions_langgraph.contracts import StreamRequest


class StreamOptionError(NamedTuple):
    reason: Literal["invalid_request", "unsupported_version", "runtime_context_failed"]
    detail: str


class StreamPlan(NamedTuple):
    kwargs: dict[str, Any]
    error: StreamOptionError | None = None
    subgraphs: bool = False
    structural: bool = False


def _scalar_mode_syntax(node: ast.expr) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in ("str", "StreamMode", "NoneType")
        case ast.Constant(value=None):
            return True
        case ast.Constant(value=str() as annotation):
            return _scalar_mode_annotation(annotation)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _scalar_mode_syntax(left) and _scalar_mode_syntax(right)
        case ast.Subscript(value=value, slice=items):
            name = value.id if isinstance(value, ast.Name) else getattr(value, "attr", "")
            arguments = items.elts if isinstance(items, ast.Tuple) else [items]
            if name == "Annotated":
                return bool(arguments) and _scalar_mode_syntax(arguments[0])
            if name == "Literal":
                return all(
                    isinstance(arg, ast.Constant)
                    and (isinstance(arg.value, str) or arg.value is None)
                    for arg in arguments
                )
            return name in ("Optional", "Union") and all(
                _scalar_mode_syntax(arg) for arg in arguments
            )
        case _:
            return False


def _scalar_mode_annotation(annotation: object) -> bool:
    if isinstance(annotation, ForwardRef):
        return _scalar_mode_annotation(annotation.__forward_arg__)
    if isinstance(annotation, str):
        try:
            return _scalar_mode_syntax(ast.parse(annotation, mode="eval").body)
        except SyntaxError:
            return False
    origin = get_origin(annotation)
    if origin is Annotated:
        return _scalar_mode_annotation(get_args(annotation)[0])
    if origin is Literal:
        return all(isinstance(arg, str) or arg is None for arg in get_args(annotation))
    if origin in (Union, UnionType):
        return all(_scalar_mode_annotation(arg) for arg in get_args(annotation))
    return annotation is str or annotation is type(None)


def unwrap_upstream_binding(method: Any) -> tuple[Any, dict[str, Any]]:
    """Follow upstream ``RunnableBindingBase`` wrappers to the bound object's method.

    Returns ``(selected_method, merged_bound_kwargs)``. Only the exact upstream
    wrapper methods are unwrapped; their ``**kwargs`` catch-all merely forwards,
    so it is not evidence the graph accepts ``version``. A custom graph with its
    own ``**kwargs`` method is not unwrapped. Inspection only; callers keep
    executing the original method.
    """
    bound_kwargs: dict[str, Any] = {}
    while getattr(method, "__func__", None) in (
        RunnableBindingBase.invoke,
        RunnableBindingBase.ainvoke,
        RunnableBindingBase.stream,
        RunnableBindingBase.astream,
    ):
        bound_kwargs = {**method.__self__.kwargs, **bound_kwargs}
        method = getattr(method.__self__.bound, method.__name__)
    return method, bound_kwargs


def prepare_stream_kwargs(
    method: Any,
    request: StreamRequest | NativeJsonStreamRequest,
    graph_name: str,
    *,
    has_context: bool = False,
) -> StreamPlan:
    """Admit options before execution; inspect bindings without changing their calls.

    Upstream's old **kwargs silently ignores version. Custom implementations keep
    their existing negotiation. Preset kwargs inform admission, never HTTP passthrough.
    """
    from azure_functions_langgraph._execution_plan import method_accepts_context, negotiate_version

    selected, bound_kwargs = unwrap_upstream_binding(method)
    bound = selected is not method
    try:
        signature = inspect.signature(selected, eval_str=False, follow_wrapped=False)
        parameters = signature.parameters
    except Exception:
        # Signature descriptors execute application code; never expose their exception secrets.
        if (
            request.version is None
            and request.subgraphs is None
            and isinstance(request.stream_mode, str)
        ):
            return StreamPlan(
                {"stream_mode": request.stream_mode},
                subgraphs=bound_kwargs.get("subgraphs") is True,
                structural=bound_kwargs.get("subgraphs") is True
                or bound_kwargs.get("version") == "v2",
            )
        return StreamPlan(
            {},
            StreamOptionError(
                "unsupported_version" if request.version is not None else "invalid_request",
                f"Graph {graph_name!r} has no inspectable stream signature",
            ),
        )
    upstream = getattr(selected, "__func__", None) in (Pregel.stream, Pregel.astream)
    if (
        upstream
        and isinstance(request.stream_mode, str)
        and request.stream_mode not in get_args(StreamMode)
    ):
        return StreamPlan(
            {},
            StreamOptionError(
                "invalid_request", "Unsupported stream mode for the installed LangGraph"
            ),
        )
    kwargs, error = negotiate_version(selected, request.version, graph_name)
    if error:
        return StreamPlan({}, StreamOptionError("unsupported_version", error))
    if "version" in kwargs:
        try:
            signature.bind_partial(request.input, **kwargs)
        except TypeError:
            return StreamPlan(
                {}, StreamOptionError("unsupported_version", "Graph cannot bind version by keyword")
            )
    mode = parameters.get("stream_mode")
    if isinstance(request.stream_mode, list) and (
        mode is None
        or mode.kind
        not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        or _scalar_mode_annotation(mode.annotation)
    ):
        return StreamPlan(
            {},
            StreamOptionError(
                "invalid_request", "Graph does not explicitly accept list stream modes"
            ),
        )
    result: dict[str, Any] = {"stream_mode": request.stream_mode, **kwargs}
    if request.subgraphs is not None:
        subgraphs = parameters.get("subgraphs")
        if subgraphs is None or subgraphs.kind not in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return StreamPlan(
                {},
                StreamOptionError(
                    "invalid_request",
                    "Graph does not explicitly accept a subgraphs keyword argument",
                ),
            )
        result["subgraphs"] = request.subgraphs
    effective = {**bound_kwargs, **result}
    if has_context and not method_accepts_context(method):
        return StreamPlan(
            {},
            StreamOptionError(
                "runtime_context_failed", "Selected graph method does not support runtime context"
            ),
        )
    binding_kwargs = {**effective, **({"context": None} if has_context else {})}
    try:
        if bound:
            signature.bind(request.input, {}, **binding_kwargs)
        else:
            signature.bind(request.input, config={}, **binding_kwargs)
    except TypeError:
        return StreamPlan(
            {},
            StreamOptionError("invalid_request", "Graph cannot bind the requested stream options"),
        )
    return StreamPlan(
        result,
        subgraphs=effective.get("subgraphs") is True,
        structural=isinstance(request.stream_mode, list)
        or effective.get("subgraphs") is True
        or effective.get("version") == "v2",
    )
