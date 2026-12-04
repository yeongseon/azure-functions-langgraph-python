from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import sys
import threading
from typing import Any

from pydantic import BaseModel
import pytest

from azure_functions_langgraph.observability import RunContext
from tests.runtime_context_support import Dependencies, RecordingObserver, Scenario


@pytest.mark.parametrize("async_mode", [False, True])
async def test_stream_close_failure_is_sanitized_after_byte_limit(
    async_mode: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    scenario = Scenario("classic", "stream", async_mode)
    unraisable: list[Any] = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)

    def stream(input: Any, *, context: Any, **kwargs: Any) -> Any:
        try:
            yield {"value": 21}
        finally:
            raise RuntimeError("cleanup-context-canary")

    async def astream(input: Any, *, context: Any, **kwargs: Any) -> Any:
        try:
            yield {"value": 21}
        finally:
            raise RuntimeError("cleanup-context-canary")

    scenario.graph.stream, scenario.graph.astream = stream, astream
    caplog.set_level(logging.DEBUG)
    status, body = await scenario.run(
        lambda ctx: Dependencies(lambda value: value), app_options={"max_stream_response_bytes": 1}
    )
    assert status == 200
    assert body.endswith(b"event: end\ndata: {}\n\n")
    assert unraisable == []
    assert "cleanup-context-canary" not in caplog.text + body.decode()
    assert scenario.observer.failures
    assert "cleanup-context-canary" not in repr(scenario.observer.failures)
    token = scenario.lock.acquire("agent", "owned")
    assert token is not None
    scenario.lock.release("agent", "owned", token)


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("surface", ["classic", "asgi"])
async def test_raising_failure_observer_cannot_log_original_context_exception(
    async_mode: bool, surface: str, caplog: pytest.LogCaptureFixture
) -> None:
    class Observer(RecordingObserver):
        def on_run_failed(self, ctx: RunContext, error: BaseException) -> None:
            raise RuntimeError("observer failed")

    scenario = Scenario(surface, "invoke", async_mode)
    scenario.observer = Observer()

    def fail(input: Any, *, context: Any, **kwargs: Any) -> Any:
        raise RuntimeError("observer-context-canary")

    async def afail(input: Any, *, context: Any, **kwargs: Any) -> Any:
        return fail(input, context=context, **kwargs)

    scenario.graph.invoke, scenario.graph.ainvoke = fail, afail
    caplog.set_level(logging.DEBUG)
    status, _ = await scenario.run(lambda ctx: Dependencies(lambda value: value))
    assert status == 500
    assert "observer-context-canary" not in caplog.text


@pytest.mark.parametrize("kind", ["model", "dataclass"])
async def test_output_fallback_errors_do_not_log_context_values(
    kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    class Output(BaseModel):
        def model_dump(self, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("output-context-canary")

    class Dependency:
        def __deepcopy__(self, memo: Any) -> Any:
            raise RuntimeError("output-context-canary")

    @dataclass
    class Data:
        value: Dependency

    scenario = Scenario("classic", "invoke", False)

    def invoke(input: Any, *, context: Any, **kwargs: Any) -> Any:
        return Output() if kind == "model" else Data(Dependency())

    scenario.graph.invoke = invoke
    caplog.set_level(logging.DEBUG)
    await scenario.run(lambda ctx: Dependencies(lambda value: value))
    assert "output-context-canary" not in caplog.text


async def test_cancelled_asgi_worker_failure_does_not_log_context(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    scenario = Scenario("asgi", "invoke", False)
    started, finish = threading.Event(), threading.Event()

    def invoke(input: Any, *, context: Any, **kwargs: Any) -> Any:
        started.set()
        assert finish.wait(5)
        raise RuntimeError("worker-context-canary")

    scenario.graph.invoke = invoke
    caplog.set_level(logging.DEBUG)
    task = asyncio.create_task(scenario.run(lambda ctx: Dependencies(lambda value: value)))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "worker-context-canary" not in caplog.text
    assert scenario.observer.failures
    for error in scenario.observer.failures:
        assert error.__context__ is None
        assert error.__cause__ is None
        assert error.__traceback__ is None
