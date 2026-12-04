"""Registered-route fixture for runtime context, with real checkpoint and lock behavior."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import inspect
import json
from typing import Any, TypedDict

import azure.functions as func
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.observability import LoggingRunObserver
from tests.test_native_run_authorization import AdmissionLock


class State(TypedDict):
    value: int


@dataclass(frozen=True)
class Dependencies:
    transform: Callable[[int], int]
    secret: str = "context-secret-canary"


class Scenario:
    def __init__(self, surface: str, endpoint: str, async_mode: bool) -> None:
        self.surface, self.endpoint, self.async_mode = surface, endpoint, async_mode
        self.lock = AdmissionLock()
        self.seen: list[Dependencies] = []
        self.saver = InMemorySaver()

        def node(state: State, runtime: Runtime[Dependencies]) -> State:
            self.seen.append(runtime.context)
            return {"value": runtime.context.transform(state["value"])}

        builder = StateGraph(State, context_schema=Dependencies)
        builder.add_node("node", node)
        builder.add_edge(START, "node")
        builder.add_edge("node", END)
        self.graph: Any = builder.compile(checkpointer=self.saver)
        self.request: Any = None

    async def run(
        self,
        factory: Any,
        *,
        authorize: Any = None,
        payload: dict[str, Any] | None = None,
        native_json: bool = False,
    ) -> tuple[int, bytes]:
        body = json.dumps(
            payload
            if payload is not None
            else {
                "input": {"value": 3},
                "config": {"configurable": {"thread_id": "owned"}},
            }
        ).encode()

        async def receive() -> Any:
            return {"type": "http.request", "body": body}

        if self.surface == "asgi":
            pytest.importorskip("azurefunctions.extensions.http.fastapi")
            from starlette.requests import Request

            from azure_functions_langgraph.streaming import StreamingLangGraphApp

            app: Any = StreamingLangGraphApp(
                authorize=authorize, thread_lock=self.lock, observer=LoggingRunObserver()
            )

            self.request = Request({"type": "http", "headers": []}, receive)
        else:
            app = LangGraphApp(
                authorize=authorize, thread_lock=self.lock, observer=LoggingRunObserver()
            )
            self.request = func.HttpRequest(method="POST", url="https://example.test", body=body)
        app.register(
            self.graph,
            "agent",
            async_mode=self.async_mode,
            context_factory=factory,
            native_json=native_json,
        )
        handlers = {
            f.get_function_name(): f.get_user_function() for f in app.function_app.get_functions()
        }
        response = handlers[f"aflg_agent_{self.endpoint}"](self.request)
        if inspect.isawaitable(response):
            response = await response
        if self.surface == "classic":
            return response.status_code, response.get_body()
        messages: list[Any] = []

        async def send(message: Any) -> None:
            messages.append(message)

        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        return messages[0]["status"], b"".join(m.get("body", b"") for m in messages)
