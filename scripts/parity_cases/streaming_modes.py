"""Supplemental fake-model traces; not a replacement for the pinned official graph."""

from __future__ import annotations

from collections.abc import Callable
import dataclasses
import inspect
import json
import re
from typing import Any

import anyio
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import BaseMessage, message_to_dict
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import Interrupt
from pydantic import JsonValue

from azure_functions_langgraph.protocols import LangGraphLike


def graph() -> LangGraphLike:
    model = FakeListChatModel(responses=["hello"])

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
        [None, "v1", "v2"] if "version" in inspect.signature(graph().stream).parameters else [None]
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
    if async_mode:

        async def collect() -> JsonValue:
            stream = getattr(target, "astream")
            return normalize([part async for part in stream(payload["input"], **kwargs)])

        return anyio.run(collect)
    stream = getattr(target, "stream")
    events = list(stream(payload["input"], **kwargs))
    return normalize(events)


def compare_modes(
    call: Callable[[str, dict[str, JsonValue]], tuple[int, str]],
    *,
    async_mode: bool = False,
    bound: bool = False,
) -> bool:
    from parity_cases.streaming_updates import parse_sse

    for payload in payloads():
        status, body = call("stream-modes", payload)
        if status != 200:
            return False
        frames = parse_sse(body)
        if not frames or frames[-1] != {"event": "end", "data": {}}:
            return False
        if any(not isinstance(frame, dict) or frame["event"] != "data" for frame in frames[:-1]):
            return False
        actual = [frame["data"] for frame in frames[:-1] if isinstance(frame, dict)]
        if json.dumps(normalize(actual), sort_keys=True) != json.dumps(
            native(payload, async_mode=async_mode, bound=bound), sort_keys=True
        ):
            return False
    return True
