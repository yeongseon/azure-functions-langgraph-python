"""Supplemental fake-model traces; not a replacement for the pinned official graph."""

from __future__ import annotations

from collections.abc import Callable, Iterator
import dataclasses
import inspect
import json
import re
from typing import Any

import anyio
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage, message_to_dict
from langchain_core.outputs import ChatGenerationChunk
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Interrupt
from pydantic import JsonValue

from azure_functions_langgraph.protocols import LangGraphLike


class ChunkModel(FakeListChatModel):
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: JsonValue,
    ) -> Iterator[ChatGenerationChunk]:
        yield from super()._stream(messages, stop, run_manager, **kwargs)
        for name, args, identifier in (
            ("weather", '{"city":', "weather-call"),
            (None, '"Seoul"}', None),
        ):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[{"name": name, "args": args, "id": identifier, "index": 0}],
                )
            )


def graph() -> LangGraphLike:
    model = ChunkModel(responses=["hello"])

    def chat(state: MessagesState) -> MessagesState:
        get_stream_writer()(
            {"progress": [1, True, None], "source": "00000000-0000-0000-0000-000000000001"}
        )
        return {"messages": [model.invoke(state["messages"])]}

    child = StateGraph(MessagesState)
    child.add_node("chat", chat)
    child.add_edge(START, "chat")
    child.add_edge("chat", END)
    parent = StateGraph(MessagesState)
    parent.add_node("child", child.compile())
    parent.add_edge(START, "child")
    parent.add_edge("child", END)
    return parent.compile()


def payloads() -> list[dict[str, JsonValue]]:
    versions = (
        [None, "v1", "v2"]
        if "version" in inspect.signature(graph().stream).parameters
        else [None, "v1"]
    )
    return [
        {
            "input": {"messages": [{"role": "user", "content": "hi", "id": "question"}]},
            "stream_mode": modes,
            **({"subgraphs": subgraphs} if subgraphs is not None else {}),
            **({"version": version} if version is not None else {}),
        }
        for version in versions
        for modes, subgraphs in (
            (["updates", "custom"], None),
            (["updates", "custom", "messages"], True),
            (["updates"], False),
            ("messages", True),
        )
    ]


def normalize(events: Any) -> JsonValue:
    def encode(value: Any) -> Any:
        if isinstance(value, BaseMessage):
            return message_to_dict(value)
        if isinstance(value, Interrupt):
            return dataclasses.asdict(value)
        raise TypeError(type(value).__name__)

    decoded = json.loads(json.dumps(events, default=encode, allow_nan=False))

    identities: dict[str, int] = {}

    def generated_id(value: str) -> str:
        return re.sub(
            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
            lambda match: f"<uuid:{identities.setdefault(match.group(), len(identities))}>",
            value,
        )

    def message(value: Any) -> None:
        if (
            isinstance(value, dict)
            and isinstance(value.get("data"), dict)
            and isinstance(value["data"].get("id"), str)
        ):
            value["data"]["id"] = generated_id(value["data"]["id"])

    for event in decoded:
        if isinstance(event, dict):
            event["ns"] = [generated_id(part) for part in event["ns"]]
            mode, payload = event["type"], event["data"]
        else:
            if isinstance(event[0], list):
                event[0] = [generated_id(part) for part in event[0]]
                mode, payload = (event[1], event[2]) if len(event) == 3 else ("messages", event[1])
            else:
                mode, payload = event
        if mode == "messages":
            message(payload[0])
            for key in ("langgraph_checkpoint_ns", "checkpoint_ns"):
                if isinstance(payload[1].get(key), str):
                    payload[1][key] = generated_id(payload[1][key])
        elif mode == "updates":
            for node in ("chat", "child"):
                for item in payload.get(node, {}).get("messages", []):
                    message(item)
    return decoded


def native(
    payload: dict[str, JsonValue], *, async_mode: bool = False, bound: bool = False
) -> JsonValue:
    kwargs = {k: v for k, v in payload.items() if k != "input"}
    target = getattr(graph(), "bind")(subgraphs=True) if bound else graph()
    if (
        kwargs.get("version") == "v1"
        and "version" not in inspect.signature(graph().stream).parameters
    ):
        kwargs.pop("version")  # Explicit HTTP v1 negotiates to the legacy native default.
    if async_mode:

        async def collect() -> JsonValue:
            stream = getattr(target, "astream")
            return normalize([part async for part in stream(payload["input"], **kwargs)])

        return anyio.run(collect)
    stream = getattr(target, "stream")
    events = list(stream(payload["input"], **kwargs))
    return normalize(events)


def scenario_complete(events: list[JsonValue], payload: dict[str, JsonValue], bound: bool) -> bool:
    modes = payload["stream_mode"]
    expected = {str(mode) for mode in modes} if isinstance(modes, list) else {str(modes)}
    nested = payload.get("subgraphs", bound)
    # The custom writer lives in the child; without subgraphs only parent updates are visible.
    if not nested:
        expected.discard("custom")
    observed = set()
    nested_modes = set()
    chunks = []
    text = []
    for event in events:
        if payload.get("version") == "v2":
            if not isinstance(event, dict) or set(event) != {"type", "ns", "data"}:
                return False
            mode, ns, data = event["type"], event["ns"], event["data"]
        else:
            match event:
                case [list() as ns, str() as mode, data] if isinstance(modes, list) and nested:
                    pass
                case [list() as ns, data] if modes == "messages" and nested:
                    mode = "messages"
                case [str() as mode, data] if isinstance(modes, list) and not nested:
                    ns = []
                case _:
                    return False
        if not isinstance(mode, str) or mode not in expected or not isinstance(ns, list):
            return False
        if ns and (
            not nested
            or len(ns) != 1
            or not isinstance(ns[0], str)
            or not ns[0].startswith("child:")
        ):
            return False
        observed.add(mode)
        if ns:
            nested_modes.add(mode)
        if mode == "messages":
            match data:
                case [
                    {
                        "type": "AIMessageChunk",
                        "data": {"content": str() as content, "tool_call_chunks": list() as tools},
                    },
                    dict(),
                ]:
                    chunks.extend(tools)
                    text.append(content)
                case _:
                    return False
    if observed != expected or (nested and nested_modes != expected):
        return False
    if "messages" in expected:
        return "".join(text) == "hello" and chunks == [
            {
                "name": "weather",
                "args": '{"city":',
                "id": "weather-call",
                "index": 0,
                "type": "tool_call_chunk",
            },
            {"name": None, "args": '"Seoul"}', "id": None, "index": 0, "type": "tool_call_chunk"},
        ]
    return True


def mode_checks(
    call: Callable[[str, dict[str, JsonValue]], tuple[int, str]],
    *,
    async_mode: bool = False,
    bound: bool = False,
) -> dict[str, bool]:
    from parity_cases.streaming_updates import parse_sse

    checks = {}
    for payload in payloads():
        modes = payload["stream_mode"]
        mode = "+".join(str(item) for item in modes) if isinstance(modes, list) else str(modes)
        name = f"{payload.get('version', 'implicit')}:{mode}:{payload.get('subgraphs', 'default')}"
        checks[name] = False
        status, body = call("stream-modes", payload)
        if status != 200:
            continue
        frames = parse_sse(body)
        if not frames or frames[-1] != {"event": "end", "data": {}}:
            continue
        if any(not isinstance(frame, dict) or frame["event"] != "data" for frame in frames[:-1]):
            continue
        actual = [frame["data"] for frame in frames[:-1] if isinstance(frame, dict)]
        if not scenario_complete(actual, payload, bound):
            continue
        checks[name] = json.dumps(normalize(actual), sort_keys=True) == json.dumps(
            native(payload, async_mode=async_mode, bound=bound), sort_keys=True
        )
    return checks


def compare_modes(
    call: Callable[[str, dict[str, JsonValue]], tuple[int, str]],
    *,
    async_mode: bool = False,
    bound: bool = False,
) -> bool:
    checks = mode_checks(call, async_mode=async_mode, bound=bound)
    return bool(checks) and all(checks.values())


def v3_capability() -> dict[str, JsonValue]:
    """Execute the upstream event API independently; never project it onto HTTP SSE."""
    from parity_cases.streaming_updates import graph as official_graph

    target = official_graph()
    try:
        stream = getattr(target, "stream_events")({"topic": "ice cream"}, version="v3")
        events = list(stream)
    except NotImplementedError:
        return {"upstream": "NotImplementedError", "http": "unsupported"}
    return {
        "upstream": "available",
        "http": "unsupported",
        "event_methods": [event["method"] for event in events],
        "output": json.loads(json.dumps(stream.output, allow_nan=False)),
    }
