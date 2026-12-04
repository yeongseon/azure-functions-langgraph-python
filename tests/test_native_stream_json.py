"""Native buffered SSE preserves graph event JSON types on both runtimes."""

from __future__ import annotations

from _collections_abc import dict_items
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
import inspect
import json
from types import SimpleNamespace
from typing import Generic, TypeVar, get_args

import azure.functions as func
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage, message_to_dict
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Interrupt, StreamMode
import pytest

from azure_functions_langgraph import LangGraphApp

T = TypeVar("T")
JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]


class _CustomValue:
    def __str__(self) -> str:
        return "custom\nvalue"

    def __deepcopy__(self, memo: dict[int, object]) -> None:
        raise TypeError("must not copy event values")


@dataclass(frozen=True, slots=True)
class _StructuralValue:
    secret: str = field(repr=False)


@dataclass(init=False)
class _DataclassMessage(AIMessage):
    pass


@dataclass(frozen=True, slots=True)
class _EventGraph(Generic[T]):
    event: T

    def invoke(self, input: dict[str, str]) -> dict[str, str]:
        return input

    # Match the graph protocol's input/config/stream_mode calling convention.
    def stream(
        self, input: dict[str, str], config: dict[str, str], stream_mode: str
    ) -> Iterator[T]:
        assert stream_mode == "messages"
        yield self.event

    async def ainvoke(self, input: dict[str, str]) -> dict[str, str]:
        return input

    async def astream(
        self, input: dict[str, str], config: dict[str, str], stream_mode: str
    ) -> AsyncIterator[T]:
        assert stream_mode == "messages"
        yield self.event


def _request() -> func.HttpRequest:
    return func.HttpRequest(
        method="POST",
        url="/api/graphs/agent/stream",
        body=b'{"input": {}, "stream_mode": "messages"}',
        headers={"Content-Type": "application/json", "X-Request-ID": "stream-json"},
    )


@pytest.mark.parametrize("async_mode", [False, True])
async def test_message_metadata_codec_matches_across_transports(async_mode: bool) -> None:
    # Given a legacy single-mode message with a nested dataclass metadata value.
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    from azure_functions_langgraph.streaming import StreamingLangGraphApp

    event = (AIMessage(content="hello", id="reply"), {"tag": _StructuralValue("secret")})
    graph = _EventGraph(event)
    bodies: list[str] = []
    for app in (LangGraphApp(), StreamingLangGraphApp()):
        app.register(graph, "agent", async_mode=async_mode)
        handler = next(
            fn.get_user_function()
            for fn in app.function_app.get_functions()
            if fn.get_function_name() == "aflg_agent_stream"
        )

        async def body() -> bytes:
            return _request().get_body()

        # When the same event crosses each registered transport.
        if isinstance(app, StreamingLangGraphApp):
            response = await handler(SimpleNamespace(body=body, headers={}))
            bodies.append("".join([frame async for frame in response.body_iterator]))
        else:
            response = await handler(_request()) if async_mode else handler(_request())
            bodies.append(response.get_body().decode())
    # Then tuple framing does not opt metadata into a different recursive codec.
    assert bodies[0] == bodies[1]
    assert json.loads(bodies[0].split("\n\n")[0].removeprefix("event: data\ndata: ")) == [
        message_to_dict(event[0]),
        {"tag": "_StructuralValue()"},
    ]


@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (
            (AIMessage(content="hello", id="reply"), {"langgraph_node": "chat"}),
            [message_to_dict(AIMessage(content="hello", id="reply")), {"langgraph_node": "chat"}],
        ),
        (
            [{"nested": [AIMessage(content="nested", id="nested-reply")]}],
            [{"nested": [message_to_dict(AIMessage(content="nested", id="nested-reply"))]}],
        ),
        (
            {"messages": [AIMessage(content="dict", id="dict-reply")]},
            {"messages": [message_to_dict(AIMessage(content="dict", id="dict-reply"))]},
        ),
        ({"plain": [1, True, None]}, {"plain": [1, True, None]}),
        ("hello\nworld", "hello\nworld"),
        (42, 42),
        (1.5, 1.5),
        (True, True),
        (None, None),
        (_CustomValue(), "custom\nvalue"),
        ([_CustomValue()], ["custom\nvalue"]),
        ({"nested": _StructuralValue("secret")}, {"nested": "_StructuralValue()"}),
        (
            {"__interrupt__": [Interrupt(value={"prompt": [_StructuralValue("visible")]}, id="p")]},
            {
                "__interrupt__": [
                    {
                        "value": {"prompt": ["_StructuralValue()"]},
                        "id": "p",
                        **(
                            {"response_schema": None}
                            if "response_schema" in inspect.signature(Interrupt).parameters
                            else {}
                        ),
                    }
                ]
            },
        ),
        (
            {"type": "values", "ns": [], "data": _StructuralValue("secret")},
            {"type": "values", "ns": [], "data": "_StructuralValue()"},
        ),
        (
            {"message": _DataclassMessage(content="hello", id="reply")},
            {"message": message_to_dict(AIMessage(content="hello", id="reply"))},
        ),
        (
            {
                "__interrupt__": [
                    Interrupt(value={"answer": [False, 0], "leaf": _CustomValue()}, id="prompt")
                ]
            },
            {
                "__interrupt__": [
                    {
                        "value": {"answer": [False, 0], "leaf": "custom\nvalue"},
                        "id": "prompt",
                        **(
                            {"response_schema": None}
                            if "response_schema" in inspect.signature(Interrupt).parameters
                            else {}
                        ),
                    }
                ]
            },
        ),
    ],
)
async def test_native_stream_preserves_json_values(
    async_mode: bool, event: T, expected: JsonValue
) -> None:
    # Given
    app = LangGraphApp()
    app.register(_EventGraph(event), "agent", async_mode=async_mode)

    # When: use the registered Azure Functions route, not the JSON helper alone.
    handler = next(
        fn.get_user_function()
        for fn in app.function_app.get_functions()
        if fn.get_function_name() == "aflg_agent_stream"
    )
    response = await handler(_request()) if async_mode else handler(_request())

    # Then: an SSE decoder sees the original JSON value and unchanged framing.
    frames = response.get_body().decode().strip().split("\n\n")
    assert len(frames) == 2
    assert frames[0].startswith("event: data\ndata: ")
    assert json.loads(frames[0].removeprefix("event: data\ndata: ")) == expected
    assert frames[1] == "event: end\ndata: {}"


@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
async def test_compiled_graph_messages_retain_message_and_metadata(async_mode: bool) -> None:
    # Given: a real LangGraph messages-mode stream, without a model or network.
    def chat(state: MessagesState) -> MessagesState:
        return {"messages": [AIMessage(content="hello", id="reply")]}

    builder = StateGraph(MessagesState)
    builder.add_node("chat", chat)
    builder.add_edge(START, "chat")
    builder.add_edge("chat", END)
    app = LangGraphApp()
    app.register(builder.compile(), "agent", async_mode=async_mode)

    # When
    reg = app._registrations["agent"]
    response = (
        await app._handle_stream_async(_request(), reg)
        if async_mode
        else app._handle_stream(_request(), reg)
    )

    # Then
    frame = response.get_body().decode().split("\n\n")[0]
    message, metadata = json.loads(frame.removeprefix("event: data\ndata: "))
    assert message == message_to_dict(AIMessage(content="hello", id="reply"))
    assert metadata["langgraph_node"] == "chat"


@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("event", [float("nan"), [float("inf")]])
async def test_native_stream_encoding_failure_keeps_error_and_end_frames(
    async_mode: bool, event: float | list[float]
) -> None:
    # Given
    app = LangGraphApp()
    app.register(_EventGraph(event), "agent", async_mode=async_mode)
    reg = app._registrations["agent"]

    # When
    response = (
        await app._handle_stream_async(_request(), reg)
        if async_mode
        else app._handle_stream(_request(), reg)
    )

    # Then
    error_frame, end_frame, trailing = response.get_body().decode().split("\n\n")
    assert json.loads(error_frame.removeprefix("event: error\ndata: ")) == {
        "error": "stream processing failed",
        "request_id": "stream-json",
    }
    assert end_frame == "event: end\ndata: {}"
    assert trailing == ""


@pytest.mark.parametrize("native_json", [False, True])
def test_prompt_hidden_fields_require_structured_opt_in(native_json: bool) -> None:
    from azure_functions_langgraph._json import dumps_native_stream

    prompt = _StructuralValue("explicitly-public")
    event = {"__interrupt__": [Interrupt(value=prompt, id="prompt")]}
    encoded = json.loads(dumps_native_stream(event, native_json=native_json))
    assert encoded["__interrupt__"][0]["value"] == (
        {"secret": "explicitly-public"} if native_json else "_StructuralValue()"
    )
    assert "explicitly-public" not in dumps_native_stream(event)
    assert json.loads(dumps_native_stream(event, structural=True))["__interrupt__"][0]["value"] == {
        "secret": "explicitly-public"
    }


def test_structured_prompt_preserves_mapping_items_disclosure() -> None:
    from azure_functions_langgraph._json import dumps_native_stream

    class PublicItems(dict[str, str]):
        def items(self) -> dict_items[str, str]:
            return {"question": self["question"]}.items()

    prompt = PublicItems(question="Approve?", secret="private-mapping-value")
    event = {"__interrupt__": [Interrupt(value=prompt, id="prompt")]}
    encoded = json.loads(dumps_native_stream(event, structural=True))
    assert encoded["__interrupt__"][0]["value"] == {"question": "Approve?"}


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("bound", [False, True])
@pytest.mark.parametrize("true_streaming", [False, True])
@pytest.mark.parametrize(
    "options",
    [
        {"stream_mode": "missing"},
        {"stream_mode": ["tools"]},
        {"stream_mode": "tools"},
        {"version": "v1"},
        {"version": "v2"},
    ],
)
async def test_installed_upstream_options_admitted_before_execution(
    async_mode: bool, bound: bool, true_streaming: bool, options: dict[str, JsonValue]
) -> None:
    # Given a real graph whose node records any execution.
    calls: list[str] = []

    def double(n: int) -> ToolMessage:
        return ToolMessage(content=str(n * 2), id="double-result", tool_call_id="call-double")

    tool = StructuredTool.from_function(double, description="Double an integer")

    def chat(state: MessagesState, config: RunnableConfig) -> MessagesState:
        calls.append("started")
        tool.invoke(
            {"type": "tool_call", "name": "double", "args": {"n": 4}, "id": "call-double"},
            config=config,
        )
        return {"messages": []}

    builder = StateGraph(MessagesState).add_node("chat", chat).add_edge(START, "chat")
    graph = builder.compile()
    supported = (
        options["version"] == "v1" or "version" in inspect.signature(graph.stream).parameters
        if "version" in options
        else "tools" in get_args(StreamMode) and "missing" not in options.values()
    )
    from azure_functions_langgraph.streaming import StreamingLangGraphApp

    if true_streaming:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    app = StreamingLangGraphApp() if true_streaming else LangGraphApp()
    app.register(graph.bind() if bound else graph, "agent", async_mode=async_mode)
    request = func.HttpRequest(
        method="POST",
        url="/stream",
        body=json.dumps({"input": {"messages": []}, **options}).encode(),
    )
    # When the selected method is called, then unsupported options reject before graph execution.
    handler = next(
        fn.get_user_function()
        for fn in app.function_app.get_functions()
        if fn.get_function_name() == "aflg_agent_stream"
    )
    if true_streaming:

        async def body() -> bytes:
            return request.get_body()

        response = await handler(SimpleNamespace(body=body, headers={}))
        response_body = (
            "".join([frame async for frame in response.body_iterator])
            if hasattr(response, "body_iterator")
            else response.body.decode()
        )
    else:
        response = await handler(request) if async_mode else handler(request)
        response_body = response.get_body().decode()
    assert response.status_code == (200 if supported else 422)
    assert calls == (["started"] if supported else [])
    if supported and "stream_mode" in options:
        mode: StreamMode | list[StreamMode] = (
            ["tools"] if isinstance(options["stream_mode"], list) else "tools"
        )
        direct = (
            [event async for event in graph.astream({"messages": []}, stream_mode=mode)]
            if async_mode
            else list(graph.stream({"messages": []}, stream_mode=mode))
        )
        tool_events = [event[1] if isinstance(event, tuple) else event for event in direct]
        assert [event["event"] for event in tool_events] == ["tool-started", "tool-finished"]
        assert tool_events[0]["input"] == {"n": 4}
        assert tool_events[1]["output"].content == "8"
        frames = response_body.strip().split("\n\n")
        assert frames[-1] == "event: end\ndata: {}"

        def encode_message(value: BaseMessage) -> dict[str, object]:
            return message_to_dict(value)

        assert [
            json.loads(frame.removeprefix("event: data\ndata: ")) for frame in frames[:-1]
        ] == json.loads(json.dumps(direct, default=encode_message))


@pytest.mark.parametrize("true_streaming", [False, True])
@pytest.mark.parametrize("mode", ["values", "checkpoints", "debug", ["values", "updates"]])
async def test_versioned_dataclass_state_preserves_fields(
    true_streaming: bool, mode: str | list[str]
) -> None:
    from azure_functions_langgraph.streaming import StreamingLangGraphApp

    @dataclass
    class State:
        count: int

    def increment(state: State) -> dict[str, int]:
        return {"count": state.count + 1}

    graph = (
        StateGraph(State)
        .add_node("increment", increment)
        .add_edge(START, "increment")
        .compile(checkpointer=InMemorySaver())
    )
    if "version" not in inspect.signature(graph.stream).parameters:
        pytest.skip("upstream has no v2 typed values")
    if true_streaming:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    app = StreamingLangGraphApp() if true_streaming else LangGraphApp()
    app.register(graph, "agent")
    handler = next(
        fn.get_user_function()
        for fn in app.function_app.get_functions()
        if fn.get_function_name() == "aflg_agent_stream"
    )
    payload = json.dumps(
        {
            "input": {"count": 4},
            "stream_mode": mode,
            "version": "v2",
            "config": {"configurable": {"thread_id": "dataclass"}},
        }
    ).encode()

    async def body() -> bytes:
        return payload

    if true_streaming:
        response = await handler(SimpleNamespace(body=body, headers={}))
        frames = [frame async for frame in response.body_iterator]
    else:
        response = handler(func.HttpRequest(method="POST", url="/stream", body=payload))
        frames = response.get_body().decode().strip().split("\n\n")
    events = [json.loads(frame.split("data: ")[1]) for frame in frames[:-1]]
    if mode == "debug":
        states = [
            event["data"]["payload"]["values"]
            for event in events
            if event["data"]["type"] == "checkpoint"
        ]
    elif mode == "checkpoints":
        states = [event["data"]["values"] for event in events]
    else:
        states = [event["data"] for event in events if event["type"] == "values"]
    assert all(isinstance(state, dict) for state in states)
    assert [state for state in states if "count" in state] == [{"count": 4}, {"count": 5}]
