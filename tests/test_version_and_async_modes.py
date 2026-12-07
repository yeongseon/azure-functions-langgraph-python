"""Offline v1-versus-v2 output shapes and native async mode through the real HTTP handlers (#825).

Formerly asserted through ``examples/versioned_output_agent``; the example's two deterministic
graphs now live here so the public JSON/SSE contract keeps a real-graph, in-process proof (no
Azure Functions host, network, credentials or model calls). The user-facing description is in
``docs/usage.md`` (Output versions, Async mode).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from importlib.metadata import version as _pkg_version
import json
from typing import Any, TypedDict

import azure.functions as func
from langgraph.graph import END, START, StateGraph
import pytest

from azure_functions_langgraph import LangGraphApp

_major, _minor = (int(p) for p in _pkg_version("langgraph").split(".")[:2])
requires_v2 = pytest.mark.skipif(
    (_major, _minor) < (1, 1),
    reason="langgraph<1.1 does not support version='v2'",
)

FINAL_STATE = {"count": 4, "history": [2, 4]}
PAYLOAD: dict[str, Any] = {"input": {"count": 1, "history": []}}
Handlers = dict[str, Callable[[func.HttpRequest], Any]]


class CounterState(TypedDict):
    count: int
    history: list[int]


def _increment(state: CounterState) -> dict[str, Any]:
    count = state["count"] + 1
    return {"count": count, "history": [*state.get("history", []), count]}


def _double(state: CounterState) -> dict[str, Any]:
    count = state["count"] * 2
    return {"count": count, "history": [*state.get("history", []), count]}


class ChatState(TypedDict, total=False):
    user_text: str
    history: list[str]
    turn_count: int
    last_reply: str


async def _greet(state: ChatState) -> dict[str, Any]:
    await asyncio.sleep(0)
    reply = f"Hello, {state.get('user_text', '')}!"
    return {"history": [*state.get("history", []), reply], "last_reply": reply}


async def _count(state: ChatState) -> dict[str, Any]:
    await asyncio.sleep(0)
    return {"turn_count": (state.get("turn_count") or 0) + 1}


def _handlers(name: str, graph: Any, **register: Any) -> Handlers:
    app = LangGraphApp()
    app.register(graph=graph, name=name, **register)
    by_name = {
        fn.get_function_name(): fn.get_user_function() for fn in app.function_app.get_functions()
    }
    return {route: by_name[f"aflg_{name}_{route}"] for route in ("invoke", "stream")}


def _call(handlers: Handlers, route: str, body: dict[str, Any]) -> Any:
    request = func.HttpRequest(
        method="POST",
        url=f"/api/graphs/g/{route}",
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    return handlers[route](request)


def _stream_data_events(response: func.HttpResponse) -> list[Any]:
    events: list[Any] = []
    for block in response.get_body().decode().split("\n\n"):
        lines = block.strip().splitlines()
        if lines and lines[0] == "event: data":
            events.append(json.loads(lines[1].removeprefix("data: ")))
    return events


def _counter_graph() -> Any:
    builder = StateGraph(CounterState)
    builder.add_node("increment", _increment)
    builder.add_node("double", _double)
    builder.add_edge(START, "increment")
    builder.add_edge("increment", "double")
    builder.add_edge("double", END)
    return builder.compile()


def _async_graph() -> Any:
    builder = StateGraph(ChatState)
    builder.add_node("greet", _greet)
    builder.add_node("count", _count)
    builder.add_edge(START, "greet")
    builder.add_edge("greet", "count")
    builder.add_edge("count", END)
    return builder.compile()


@pytest.fixture()
def handlers() -> Handlers:
    return _handlers("g", _counter_graph())


def _invoke(handlers: Handlers, **extra: Any) -> dict[str, Any]:
    resp = _call(handlers, "invoke", {**PAYLOAD, **extra})
    assert resp.status_code == 200
    body: dict[str, Any] = json.loads(resp.get_body())
    return body


def test_invoke_v1_is_flat_state(handlers: Handlers) -> None:
    body = _invoke(handlers)
    assert body == {"output": FINAL_STATE}


@requires_v2
def test_invoke_v2_wraps_state_in_graph_output(handlers: Handlers) -> None:
    body = _invoke(handlers, version="v2")
    assert body == {"output": {"value": FINAL_STATE, "interrupts": []}}


def test_stream_v1_events_are_bare_state_snapshots(handlers: Handlers) -> None:
    resp = _call(handlers, "stream", {**PAYLOAD, "stream_mode": "values"})
    assert resp.status_code == 200
    events = _stream_data_events(resp)
    assert events == [
        {"count": 1, "history": []},
        {"count": 2, "history": [2]},
        FINAL_STATE,
    ]


@requires_v2
def test_stream_v2_events_are_stream_parts(handlers: Handlers) -> None:
    resp = _call(handlers, "stream", {**PAYLOAD, "stream_mode": "values", "version": "v2"})
    assert resp.status_code == 200
    events = _stream_data_events(resp)
    assert len(events) == 3
    for event in events:
        assert set(event) == {"type", "ns", "data", "interrupts"}
        assert event["type"] == "values"
        assert event["ns"] == []
        assert event["interrupts"] == []
    assert events[-1]["data"] == FINAL_STATE


@requires_v2
def test_v2_stream_payload_equals_v1_stream_payload(handlers: Handlers) -> None:
    """Migration invariant: v2 only wraps each v1 snapshot; the state itself is unchanged."""
    v1 = _stream_data_events(_call(handlers, "stream", {**PAYLOAD, "stream_mode": "values"}))
    v2 = _stream_data_events(
        _call(handlers, "stream", {**PAYLOAD, "stream_mode": "values", "version": "v2"})
    )
    assert [e["data"] for e in v2] == v1


def test_unknown_version_is_rejected(handlers: Handlers) -> None:
    resp: Any = _call(handlers, "invoke", {**PAYLOAD, "version": "v9"})
    assert resp.status_code == 422


def _async_handlers() -> Handlers:
    return _handlers("async_agent", _async_graph(), async_mode=True)


def _async_call(handler: Any, route: str, body: dict[str, Any]) -> Any:
    request = func.HttpRequest(
        method="POST",
        url=f"/api/graphs/async_agent/{route}",
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    return asyncio.run(handler(request))


ASYNC_INPUT = {"user_text": "Ada", "history": [], "turn_count": 0}
ASYNC_FINAL = {
    "user_text": "Ada",
    "history": ["Hello, Ada!"],
    "turn_count": 1,
    "last_reply": "Hello, Ada!",
}


def test_async_mode_invoke_awaits_ainvoke() -> None:
    handlers = _async_handlers()
    assert asyncio.iscoroutinefunction(handlers["invoke"])
    resp = _async_call(handlers["invoke"], "invoke", {"input": ASYNC_INPUT})
    assert resp.status_code == 200
    assert json.loads(resp.get_body()) == {"output": ASYNC_FINAL}


def test_async_graph_nodes_are_real_coroutines() -> None:
    assert asyncio.iscoroutinefunction(_greet)
    assert asyncio.iscoroutinefunction(_count)


def test_async_mode_stream_emits_buffered_sse_snapshots() -> None:
    handlers = _async_handlers()
    assert asyncio.iscoroutinefunction(handlers["stream"])
    resp = _async_call(
        handlers["stream"], "stream", {"input": ASYNC_INPUT, "stream_mode": "values"}
    )
    assert resp.status_code == 200
    body = resp.get_body().decode()
    data_lines = [ln[len("data: ") :] for ln in body.splitlines() if ln.startswith("data: ")]
    snapshots = [json.loads(ln) for ln in data_lines[:-1]]
    assert snapshots == [
        ASYNC_INPUT,
        {**ASYNC_INPUT, "history": ["Hello, Ada!"], "last_reply": "Hello, Ada!"},
        ASYNC_FINAL,
    ]
    assert data_lines[-1] == "{}"
    assert body.rstrip().endswith("event: end\ndata: {}")
