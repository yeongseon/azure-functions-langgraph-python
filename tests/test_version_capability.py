from collections.abc import Iterator
from functools import wraps
import inspect
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.runnables import Runnable, RunnableBinding
from langgraph.graph import END, START, StateGraph
from langgraph.types import StreamMode
import pytest

from azure_functions_langgraph._execution_plan import (
    method_accepts_context,
    method_accepts_version,
    negotiate_version,
    prepare_context,
    prepare_context_async,
    prepare_stream_kwargs,
)
from azure_functions_langgraph.contracts import StreamRequest


def test_method_accepts_explicit_version_param() -> None:
    # Given a callable with an explicit keyword-only version parameter.
    def fn(input: str, *, version: str | None = None) -> None: ...

    # When probing its version capability.
    accepts_version = method_accepts_version(fn)

    # Then version can be forwarded.
    assert accepts_version is True


def test_method_accepts_var_keyword() -> None:
    # Given a callable accepting arbitrary keyword arguments.
    def fn(input: str, **kwargs: object) -> None: ...

    # When probing its version capability.
    accepts_version = method_accepts_version(fn)

    # Then version can be forwarded through the catch-all.
    assert accepts_version is True


def test_method_without_version_rejected() -> None:
    # Given a callable with no version parameter or keyword catch-all.
    def fn(input: str, config: str | None = None) -> None: ...

    # When probing its version capability.
    accepts_version = method_accepts_version(fn)

    # Then version must not be forwarded.
    assert accepts_version is False


@pytest.mark.parametrize("subgraphs", [None, False, True])
def test_stream_preparation_preserves_options(subgraphs: bool | None) -> None:
    # Given explicit supported parameters with a distinct upstream default.
    def stream(
        input: str, *, stream_mode: str | list[str], subgraphs: bool = True, **kwargs: object
    ) -> None: ...

    request = StreamRequest.model_validate(
        {
            "input": {},
            "stream_mode": ["custom", "updates", "custom"],
            "subgraphs": subgraphs,
            "arbitrary": "never-forwarded",
            "version": "v1",
        }
    )
    # When preparing, then ordering/duplicates survive and optional absence stays absent.
    plan = prepare_stream_kwargs(stream, request, "agent")
    assert plan.error is None
    assert plan.kwargs == {
        "stream_mode": ["custom", "updates", "custom"],
        "version": "v1",
        **({"subgraphs": subgraphs} if subgraphs is not None else {}),
    }


@pytest.mark.parametrize("option", [{"subgraphs": True}, {"stream_mode": ["updates"]}])
def test_stream_preflight_checks_outer_callable(option: dict[str, Any]) -> None:
    # Given a decorator advertising options that its actual callable does not accept.
    def inner(
        input: object, config: object, *, stream_mode: str | list[str], subgraphs: bool = False
    ) -> None: ...

    @wraps(inner)
    def outer(input: object, config: object, **kwargs: object) -> None: ...

    # When admitting against the actual callable, then no misleading wrapped signature is used.
    plan = prepare_stream_kwargs(outer, StreamRequest(input={}, **option), "agent")
    assert plan.error is not None
    assert plan.error.reason == "invalid_request"


def test_stream_list_requires_explicit_mode_but_string_keeps_catchall_support() -> None:
    # Given a legacy custom method that may ignore arbitrary keywords.
    def stream(input: object, config: object, **kwargs: object) -> None: ...

    # When requesting a list, then catch-all kwargs alone cannot advertise list support.
    plan = prepare_stream_kwargs(stream, StreamRequest(input={}, stream_mode=["updates"]), "agent")
    assert plan.error is not None
    assert plan.error.reason == "invalid_request"
    assert (
        prepare_stream_kwargs(
            stream, StreamRequest(input={}, stream_mode="custom-mode"), "agent"
        ).error
        is None
    )


@pytest.mark.parametrize(
    "annotation",
    [
        StreamMode,
        str | None,
        Literal["values", "updates"],
        "StreamMode",
        "str | None",
        "Optional[str]",
        "Literal['values', 'updates']",
        Annotated[str, "mode"],
        "Annotated[str, 'mode']",
    ],
)
def test_stream_list_rejects_scalar_annotations(annotation: object) -> None:
    def stream(input: object, config: object, *, stream_mode: object) -> None: ...

    stream.__annotations__["stream_mode"] = annotation
    plan = prepare_stream_kwargs(stream, StreamRequest(input={}, stream_mode=["updates"]), "agent")
    assert plan.error is not None
    assert plan.error.reason == "invalid_request"
    assert (
        prepare_stream_kwargs(stream, StreamRequest(input={}, stream_mode="updates"), "agent").error
        is None
    )


def test_stream_preparation_rejects_positional_or_missing_keywords() -> None:
    # Given signatures which cannot receive requested keyword options.
    def positional(input: str, stream_mode: str, /) -> None: ...
    def absent(input: str) -> None: ...
    def positional_version(version: str, /) -> None: ...
    def variadic(input: str, *stream_mode: str) -> None: ...
    def required(input: str, stream_mode: str, /, **kwargs: object) -> None: ...

    # When preparing, then reject before calling any method.
    for method, payload in (
        (positional, {}),
        (absent, {}),
        (positional_version, {"version": "v2"}),
        (variadic, {}),
        (required, {}),
    ):
        plan = prepare_stream_kwargs(
            method, StreamRequest.model_validate({"input": {}, **payload}), "agent"
        )
        assert plan.error is not None


def test_version_catchall_preserves_legacy_negotiation() -> None:
    def stream(input: str, **version: object) -> None: ...

    plan = prepare_stream_kwargs(stream, StreamRequest(input={}, version="v2"), "agent")
    assert plan.error is None
    assert plan.kwargs == {"version": "v2", "stream_mode": "values"}


def test_bound_graph_presets_and_positional_config_remain_callable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Custom(Runnable[dict[str, int], dict[str, int]]):
        def invoke(
            self, input: dict[str, int], config: Any = None, **kwargs: Any
        ) -> dict[str, int]:
            return input

    def stream(
        self: Custom, input: dict[str, int], config: Any = None, /, *, custom: str, **kwargs: Any
    ) -> Iterator[dict[str, int]]:
        assert custom == "preset"
        yield input

    monkeypatch.setattr(Custom, "stream", stream)
    graph = Custom().bind(custom="preset")
    plan = prepare_stream_kwargs(graph.stream, StreamRequest(input={"count": 4}), "agent")
    assert plan.error is None
    assert plan.kwargs == {"stream_mode": "values"}
    assert list(graph.stream({"count": 4}, config={}, **plan.kwargs)) == [{"count": 4}]


class _State(TypedDict):
    value: int


@pytest.mark.parametrize("name", ["invoke", "ainvoke", "stream", "astream"])
def test_bound_upstream_graph_negotiates_like_its_bound_graph(name: str) -> None:
    # Given an upstream graph and the same graph behind a RunnableBinding.
    builder = StateGraph(_State)
    builder.add_node("n", lambda state: {"value": state["value"]})
    builder.add_edge(START, "n")
    builder.add_edge("n", END)
    graph = builder.compile()
    bound = RunnableBinding(bound=graph, kwargs={})

    # When negotiating "v2" on every execution method.
    bare = negotiate_version(getattr(graph, name), "v2", "g")
    wrapped = negotiate_version(getattr(bound, name), "v2", "g")

    # Then the wrapper's forwarding **kwargs never counts as version support.
    assert wrapped == bare


def test_builtin_without_version_rejected() -> None:
    # Given a builtin without a version parameter or keyword catch-all.
    method = print

    # When probing its version capability.
    accepts_version = method_accepts_version(method)

    # Then version must not be forwarded, whether its signature is inspectable or not.
    assert accepts_version is False


@pytest.mark.parametrize("error_type", (TypeError, ValueError))
def test_uninspectable_method_rejected(error_type: type[Exception]) -> None:
    # Given a callable whose signature cannot be inspected.
    class Opaque:
        @property
        def __signature__(self) -> inspect.Signature:
            raise error_type("no signature")

        def __call__(self, input: str) -> None: ...

    method = Opaque()

    # When probing its version capability.
    accepts_version = method_accepts_version(method)

    # Then failed introspection must not advertise version support.
    assert accepts_version is False
    assert prepare_stream_kwargs(method, StreamRequest(input={}), "agent") == (
        {"stream_mode": "values"},
        None,
        False,
        False,
    )
    plan = prepare_stream_kwargs(
        method, StreamRequest.model_validate({"input": {}, "subgraphs": True}), "agent"
    )
    assert plan.error is not None
    assert method_accepts_context(method) is False


async def test_context_preserves_explicit_none_and_accepts_sync_factory_on_async_route() -> None:
    def method(input: str, *, context: object) -> None: ...

    assert prepare_context(method, lambda auth: None, "authorized") == {"context": None}
    assert await prepare_context_async(method, lambda auth: None, "authorized") == {"context": None}


def test_context_rejects_positional_only_parameter() -> None:
    def method(context: object, /) -> None: ...

    assert method_accepts_context(method) is False


def test_context_does_not_trust_wrapped_signature_or_input_parameter_name() -> None:
    def upstream(input: str, *, context: object) -> None: ...

    @wraps(upstream)
    def wrapper(input: str, **kwargs: object) -> None: ...

    def context_named_input(context: object) -> None: ...

    assert method_accepts_context(wrapper) is False
    assert method_accepts_context(context_named_input) is False


async def test_context_cancellation_propagates() -> None:
    import asyncio

    def method(input: str, *, context: object) -> None: ...

    async def factory(auth: str) -> object:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await prepare_context_async(method, factory, "authorized")


def test_sync_rejection_requires_task_owner_to_drain_stopped_loop() -> None:
    import asyncio

    def method(input: str, *, context: object) -> None: ...

    async def pending() -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            raise RuntimeError("stopped-loop-context-canary")

    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(pending())
        loop.run_until_complete(asyncio.sleep(0))
        rejection = prepare_context(method, lambda auth: task, "authorized")
        assert rejection == (500, "Runtime context factory must be synchronous on this route")
        assert task.cancelling() == 1
        assert not task.done()
        loop.run_until_complete(asyncio.sleep(0))
        assert task.done()
    finally:
        loop.close()
