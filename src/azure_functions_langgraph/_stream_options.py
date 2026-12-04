"""Native stream capability admission, including transparent LangChain bindings."""

from __future__ import annotations

import inspect
from typing import Any, Literal, NamedTuple, get_args

from langchain_core.runnables.base import RunnableBindingBase
from langgraph.pregel import Pregel
from langgraph.types import StreamMode

from azure_functions_langgraph.contracts import StreamRequest


class StreamOptionError(NamedTuple):
    reason: Literal["invalid_request", "unsupported_version"]
    detail: str


class StreamPlan(NamedTuple):
    kwargs: dict[str, Any]
    error: StreamOptionError | None = None
    subgraphs: bool = False
    structural: bool = False


def prepare_stream_kwargs(method: Any, request: StreamRequest, graph_name: str) -> StreamPlan:
    """Admit options before execution; inspect bindings without changing their calls.

    Upstream's old **kwargs silently ignores version. Custom implementations keep
    their existing negotiation. Preset kwargs inform admission, never HTTP passthrough.
    """
    from azure_functions_langgraph._execution_plan import negotiate_version

    selected = method
    bound_kwargs: dict[str, Any] = {}
    bound = False
    while getattr(selected, "__func__", None) in (
        RunnableBindingBase.stream,
        RunnableBindingBase.astream,
    ):
        bound = True
        bound_kwargs = {**selected.__self__.kwargs, **bound_kwargs}
        selected = getattr(selected.__self__.bound, selected.__name__)
    try:
        signature = inspect.signature(selected, eval_str=False)
        parameters = signature.parameters
    except (TypeError, ValueError):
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
    if request.version is not None and upstream and "version" not in parameters:
        return StreamPlan(
            {},
            StreamOptionError(
                "unsupported_version", "Stream output version requires langgraph>=1.1"
            ),
        )
    kwargs, error = negotiate_version(selected, request.version, graph_name)
    if error:
        return StreamPlan({}, StreamOptionError("unsupported_version", error))
    if request.version is not None:
        try:
            signature.bind_partial(request.input, version=request.version)
        except TypeError:
            return StreamPlan(
                {}, StreamOptionError("unsupported_version", "Graph cannot bind version by keyword")
            )
    mode = parameters.get("stream_mode")
    if (
        isinstance(request.stream_mode, list)
        and mode is not None
        and mode.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        and mode.annotation in (str, "str", "builtins.str")
    ):
        return StreamPlan(
            {},
            StreamOptionError(
                "invalid_request", "Graph stream_mode parameter accepts only a single string"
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
    try:
        if bound:
            signature.bind(request.input, {}, **effective)
        else:
            signature.bind(request.input, config={}, **effective)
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
