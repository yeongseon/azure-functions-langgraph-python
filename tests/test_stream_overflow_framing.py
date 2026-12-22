from __future__ import annotations

import json
from typing import Any

import azure.functions as func
import pytest

from azure_functions_langgraph import LangGraphApp


class _Graph:
    checkpointer = None

    def invoke(self, input: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
        return input

    def stream(
        self,
        input: dict[str, Any],
        config: dict[str, Any] | None = None,
        stream_mode: str = "values",
    ) -> list[dict[str, str]]:
        return [{"value": "too large"}]

    async def ainvoke(
        self, input: dict[str, Any], config: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return input

    async def astream(
        self,
        input: dict[str, Any],
        config: dict[str, Any] | None = None,
        stream_mode: str = "values",
    ) -> Any:
        yield {"value": "too large"}


class _FailingGraph(_Graph):
    def stream(
        self,
        input: dict[str, Any],
        config: dict[str, Any] | None = None,
        stream_mode: str = "values",
    ) -> Any:
        yield {"value": "x" * 64}
        raise RuntimeError("graph failed")

    async def astream(
        self,
        input: dict[str, Any],
        config: dict[str, Any] | None = None,
        stream_mode: str = "values",
    ) -> Any:
        yield {"value": "x" * 64}
        raise RuntimeError("graph failed")


def _request() -> func.HttpRequest:
    return func.HttpRequest(
        method="POST",
        url="/api/graphs/agent/stream",
        body=json.dumps({"input": {}}).encode(),
        headers={"Content-Type": "application/json"},
    )


@pytest.mark.parametrize("async_mode", [False, True])
async def test_overflow_stream_has_one_error_and_terminal_event(async_mode: bool) -> None:
    # Given
    app = LangGraphApp(max_stream_response_bytes=1)
    app.register(graph=_Graph(), name="agent", async_mode=async_mode)

    # When
    if async_mode:
        response = await app._handle_stream_async(_request(), app._registrations["agent"])
    else:
        response = app._handle_stream(_request(), app._registrations["agent"])

    # Then
    body = response.get_body().decode()
    assert body.count("event: error") == 1
    assert body.endswith("event: end\ndata: {}\n\n")


@pytest.mark.parametrize("async_mode", [False, True])
async def test_terminal_processing_error_survives_near_buffer_cap(async_mode: bool) -> None:
    # Given a data frame that fits under the cap with less room than the
    # terminal error frame needs, then a graph failure.
    cap = 100
    app = LangGraphApp(max_stream_response_bytes=cap)
    app.register(graph=_FailingGraph(), name="agent", async_mode=async_mode)

    # When
    if async_mode:
        response = await app._handle_stream_async(_request(), app._registrations["agent"])
    else:
        response = app._handle_stream(_request(), app._registrations["agent"])

    # Then the execution error is preserved as the single terminal error,
    # within the bounded terminal-frame allowance beyond the data cap.
    body = response.get_body().decode()
    assert '"error": "stream processing failed"' in body
    assert "exceeded max buffered size" not in body
    assert body.count("event: error") == 1
    assert body.endswith("event: end\ndata: {}\n\n")
    assert len(body.encode()) <= cap + 200
