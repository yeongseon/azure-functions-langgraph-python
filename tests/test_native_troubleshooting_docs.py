"""Native invoke answers a bare payload with the documented 422 shape (#939)."""

from __future__ import annotations

import json
import re
import types
from typing import Any

import azure.functions as func

from azure_functions_langgraph._handlers import handle_invoke


class _DummyLock:
    def acquire(self, graph_name: str, thread_id: str, timeout: float = 0.0) -> str | None:
        return None

    def release(self, graph_name: str, thread_id: str, token: str) -> None:
        pass


class _DummyGraph:
    def invoke(self, graph_input: Any, config: Any = None) -> dict[str, bool]:
        return {"ok": True}


def _invoke_handler(body: dict[str, Any]) -> func.HttpResponse:
    reg = types.SimpleNamespace(
        name="simple_agent",
        graph=_DummyGraph(),
        stream_enabled=True,
        allowed_configurable_keys=frozenset({"locale"}),
    )
    req = func.HttpRequest(
        method="POST",
        url="http://localhost:7071/api/graphs/simple_agent/invoke",
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    return handle_invoke(
        req,
        reg,
        thread_lock=_DummyLock(),
        max_request_body_bytes=1_000_000,
        max_input_depth=20,
        max_input_nodes=1_000,
    )


def test_native_handler_emits_quoted_422_shape() -> None:
    # Bare payload without "input" envelope (Step 2)
    res = _invoke_handler({"messages": [{"role": "human", "content": "World"}]})
    assert res.status_code == 422
    data = json.loads(res.get_body())
    assert data["error"] == "error"
    assert data["detail"] == [{"loc": ["input"], "type": "missing"}]
    assert re.fullmatch(r"[0-9a-f]{32}", data["request_id"])
