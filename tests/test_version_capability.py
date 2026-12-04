from collections.abc import Iterator
import inspect
from typing import Any

from langchain_core.runnables import Runnable
import pytest

from azure_functions_langgraph._execution_plan import method_accepts_version, prepare_stream_kwargs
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
    def stream(input: str, *, subgraphs: bool = True, **kwargs: object) -> None: ...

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
