from __future__ import annotations

from collections.abc import Iterator
import json
from types import SimpleNamespace
from typing import Annotated, ForwardRef

import azure.functions as func
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._stream_options import _scalar_mode_annotation


class ScalarGraph:
    """Record execution so preflight rejection cannot hide a graph call."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def invoke(self, input: dict[str, str]) -> dict[str, str]:
        return input

    def stream(
        self,
        input: dict[str, str],
        config: dict[str, str],
        stream_mode: "str",  # noqa: UP037 - regression requires quoted postponed annotation
    ) -> Iterator[dict[str, str]]:
        self.calls.append(stream_mode)
        yield {"mode": stream_mode.upper()}


@pytest.mark.parametrize("transport", ["classic", "asgi"])
async def test_list_mode_rejected_before_quoted_scalar_graph_executes(transport: str) -> None:
    # Given a real graph with an explicitly quoted annotation in a postponed module.
    graph = ScalarGraph()
    app: LangGraphApp | StreamingLangGraphApp = LangGraphApp()
    if transport == "asgi":
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
        from azure_functions_langgraph.streaming import StreamingLangGraphApp

        app = StreamingLangGraphApp()
    app.register(graph, "agent")
    handler = next(
        fn.get_user_function()
        for fn in app.function_app.get_functions()
        if fn.get_function_name() == "aflg_agent_stream"
    )
    payload = b'{"input": {}, "stream_mode": ["updates"]}'

    async def body() -> bytes:
        return payload

    # When a list is sent through the registered route.
    if transport == "asgi":
        response = await handler(SimpleNamespace(body=body, headers={}))
        if response.status_code == 200:
            response_body = "".join([frame async for frame in response.body_iterator])
        else:
            response_body = response.body
    else:
        response = handler(func.HttpRequest(method="POST", url="/", body=payload))
        response_body = response.get_body()

    # Then rejection is an HTTP error before execution, not an SSE error after 200.
    assert response.status_code == 422
    assert json.loads(response_body)["error"]
    assert graph.calls == []


@pytest.mark.parametrize(
    ("annotation", "scalar"),
    [
        ("str", True),
        ("'str'", True),
        (ForwardRef("str"), True),
        (Annotated[ForwardRef("str"), "mode"], True),
        ('"builtins.str"', True),
        ("\"typing.Optional['str']\"", True),
        ("typing.Union['str', None]", True),
        ("typing.Annotated['str', 'mode']", True),
        ("'typing.Literal[\"updates\"]'", True),
        ("typing.Any", False),
        ("'typing.Any'", False),
        ("'str | list[str]'", False),
        ("'UnknownMode'", False),
        (ForwardRef("UnknownMode"), False),
        (ForwardRef("str | list[str]"), False),
        ("'str | UnknownMode'", False),
        ("'str['", False),
        ("'__import__(\"missing_annotation_module\")'", False),
    ],
)
def test_annotation_text_preserves_scalar_admission(annotation: object, scalar: bool) -> None:
    # Given annotation text, including unresolved names and expressions that must not execute.
    # When classifying it syntactically, then only known scalar forms reject mode lists.
    assert _scalar_mode_annotation(annotation) is scalar
