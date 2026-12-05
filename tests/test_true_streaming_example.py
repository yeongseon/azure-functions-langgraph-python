from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import time
from typing import Any

import pytest

from azure_functions_langgraph.observability import NoOpRunObserver
from azure_functions_langgraph.streaming import StreamingLangGraphApp, _import_fastapi_extension
from tests.example_imports import load_example_file

ROOT = Path(__file__).resolve().parents[1]
GRAPH_PATH = ROOT / "examples" / "true_streaming_agent" / "graph.py"


class Request:
    def __init__(self, payload: dict[str, object]) -> None:
        self._body = json.dumps(payload).encode()

    async def body(self) -> bytes:
        return self._body


async def test_example_emits_first_frame_before_completion() -> None:
    # Given: the real delayed example graph and streaming response iterator
    spec = importlib.util.spec_from_file_location("true_streaming_graph", GRAPH_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    app = StreamingLangGraphApp()
    app.register(graph=module.compiled_graph, name="true_streaming_agent")
    registration = app._registrations["true_streaming_agent"]
    assert app.thread_lock is not None
    extension = _import_fastapi_extension()
    response = await app._handle_stream(
        Request(
            {
                "input": {
                    "messages": [{"role": "human", "content": "hello world"}],
                    "tokens": [],
                    "fail_at_second_step": False,
                },
                "config": {"configurable": {"thread_id": "local-timing"}},
                "stream_mode": "updates",
            }
        ),
        registration,
        False,
        extension.JSONResponse,
        extension.StreamingResponse,
        NoOpRunObserver(),
        app.thread_lock,
    )

    # When: the real response body is consumed frame by frame
    started = time.perf_counter()
    iterator = response.body_iterator.__aiter__()
    first_frame = await iterator.__anext__()
    first_elapsed = time.perf_counter() - started
    remaining = [frame async for frame in iterator]
    completed_elapsed = time.perf_counter() - started

    # Then: a data frame arrives while later graph steps are still executing
    assert "event: data" in first_frame
    assert remaining[-1] == "event: end\ndata: {}\n\n"
    assert first_elapsed < completed_elapsed - 0.3


EXAMPLE = ROOT / "examples" / "true_streaming_agent"
DENIED_BODY = {"error": "error", "detail": "Access denied", "request_id": "demo"}


@pytest.fixture
def demo() -> Any:
    pytest.importorskip("starlette")
    module = load_example_file(EXAMPLE / "authz_demo.py", "_examples_streaming_authz_demo")
    module.EXECUTIONS.clear()
    return module


async def test_allowed_request_runs_graph_and_streams(demo: Any) -> None:
    handler = demo.stream_handler()
    status, body = await demo.drive(
        await handler(demo.make_request("demo-token-alice", "alice-thread", "hi"))
    )
    assert status == 200
    assert demo.EXECUTIONS == ["hi"]
    assert "event: data" in body and "echo: hi" in body
    assert body.rstrip().endswith("event: end\ndata: {}")


@pytest.mark.parametrize(
    ("token", "thread", "expected"),
    [
        (None, "alice-thread", 401),
        ("not-a-real-token", "alice-thread", 401),
        ("demo-token-bob", "alice-thread", 403),
        ("demo-token-alice", "bob-thread", 403),
        ("demo-token-alice", None, 403),
    ],
)
async def test_denied_request_never_starts_graph_or_leaks(
    demo: Any,
    token: str | None,
    thread: str | None,
    expected: int,
) -> None:
    handler = demo.stream_handler()
    status, body = await demo.drive(await handler(demo.make_request(token, thread)))
    assert status == expected
    assert demo.EXECUTIONS == []
    assert json.loads(body) == DENIED_BODY
    for leaked in ("internal-note-canary", "alice-thread", "demo-token", "echo:"):
        assert leaked not in body


def test_function_key_layer_is_independent_of_policy(demo: Any) -> None:
    import azure.functions as func

    app = demo.langgraph_app
    assert app.auth_level == func.AuthLevel.FUNCTION
    assert app.authorize is not None
