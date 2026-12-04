"""Supplemental handler diagnostic, not an additional official scenario or host claim."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import inspect
import json
from typing import TypedDict

import azure.functions as func
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp


class State(TypedDict):
    value: int


@dataclass(frozen=True)
class Context:
    transform: Callable[[int], int]


def run() -> dict[str, JsonValue]:
    if "context_factory" not in inspect.signature(LangGraphApp.register).parameters:
        return {"supported": False, "reason": "installed adapter lacks context_factory"}
    seen: list[Context] = []

    def node(state: State, runtime: Runtime[Context]) -> State:
        seen.append(runtime.context)
        return {"value": runtime.context.transform(state["value"])}

    builder = StateGraph(State, context_schema=Context)
    builder.add_node("node", node)
    builder.add_edge(START, "node")
    builder.add_edge("node", END)
    graph = builder.compile()
    dependency = Context(lambda value: value * 7)
    expected = graph.invoke({"value": 3}, context=dependency)
    expected_events = list(graph.stream({"value": 3}, context=dependency, stream_mode="values"))
    app = LangGraphApp()
    app.register(graph, "context_probe", context_factory=lambda authorization: dependency)
    handlers = {
        f.get_function_name(): f.get_user_function() for f in app.function_app.get_functions()
    }
    seen.clear()
    outputs: dict[str, JsonValue] = {}
    for operation in ("invoke", "stream"):
        response = handlers[f"aflg_context_probe_{operation}"](
            func.HttpRequest(method="POST", url=f"/{operation}", body=b'{"input":{"value":3}}')
        )
        if response.status_code != 200:
            raise RuntimeError("runtime context diagnostic failed before execution")
        body = response.get_body().decode()
        if operation == "invoke":
            outputs[operation] = json.loads(body)["output"]
        else:
            frames = [frame.split("\n", 1) for frame in body.removesuffix("\n\n").split("\n\n")]
            if (
                not body.endswith("\n\n")
                or not frames
                or frames[-1] != ["event: end", "data: {}"]
                or any(
                    event != "event: data" or not data.startswith("data: ") or "\n" in data
                    for event, data in frames[:-1]
                )
            ):
                raise RuntimeError("runtime context stream did not complete successfully")
            outputs[operation] = [
                json.loads(data.removeprefix("data: ")) for _, data in frames[:-1]
            ]
    if (
        outputs["invoke"] != expected
        or expected != {"value": 21}
        or outputs["stream"] != expected_events
        or len(seen) != 2
        or not all(value is dependency for value in seen)
    ):
        raise RuntimeError("runtime context direct/handler outcomes differ")
    return {"supported": True, "level": "registered-handler", "matched": True, **outputs}
