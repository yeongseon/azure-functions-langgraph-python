from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
import sys
import threading
import traceback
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
    assert body.count(b"event: error") == 1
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


async def test_stream_worker_failure_preserves_caller_cancellation() -> None:
    from azure_functions_langgraph.streaming import _await_sync_worker

    release = asyncio.Event()

    async def worker() -> None:
        await release.wait()
        raise RuntimeError("stream-worker-canary")

    task = asyncio.create_task(worker())
    waiter = asyncio.create_task(_await_sync_worker(task))
    await asyncio.sleep(0)
    waiter.cancel()
    asyncio.get_running_loop().call_soon(release.set)
    with pytest.raises(asyncio.CancelledError):
        await waiter


async def test_disconnect_during_data_cannot_leak_context_through_cleanup(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pytest.importorskip("starlette")
    from starlette.requests import ClientDisconnect
    from starlette.responses import StreamingResponse

    from azure_functions_langgraph._stream_response import DeferredStreamingResponse
    from azure_functions_langgraph.locks import InProcessThreadLock
    from azure_functions_langgraph.observability import new_run_context
    from azure_functions_langgraph.streaming import _sse_event_stream

    cleanup: list[str] = []

    class Lock(InProcessThreadLock):
        def release(self, graph_name: str, thread_id: str, token: str) -> None:
            cleanup.append("release")
            super().release(graph_name, thread_id, token)
            raise RuntimeError("disconnect-release-canary")

    class Graph:
        def stream(self, input: Any, *, context: Any, **kwargs: Any) -> Any:
            try:
                yield {"value": 21}
            finally:
                cleanup.append("close")
                raise RuntimeError("disconnect-context-canary")

    lock = Lock()
    token = lock.acquire("agent", "owned")
    observer = RecordingObserver()
    stream = _sse_event_stream(
        graph=Graph(),
        graph_name="agent",
        input_={},
        config={},
        stream_mode="values",
        version_kwargs={"context": Dependencies(lambda value: value)},
        thread_id="owned",
        lock_token=token,
        thread_lock=lock,
        observer=observer,
        ctx=new_run_context("agent", "stream"),
        max_stream_events=10,
    )
    caplog.set_level(logging.DEBUG)

    async def prepare() -> StreamingResponse:
        return StreamingResponse(stream)

    async def receive() -> Any:
        return {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.body":
            assert message["body"].startswith(b"event: data")
            assert cleanup == []
            assert lock.acquire("agent", "owned") is None
            raise OSError("client disconnected")

    response = DeferredStreamingResponse(prepare, "disconnect-test")
    with pytest.raises(ClientDisconnect):
        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
    assert cleanup == ["close", "release"]
    assert "disconnect-context-canary" not in caplog.text
    assert "disconnect-release-canary" not in caplog.text
    assert len(observer.failures) == 1
    assert isinstance(observer.failures[0], GeneratorExit)


@pytest.mark.parametrize("during_cleanup", [False, True])
async def test_cancelling_stream_with_raising_observer_hides_exception_chain(
    during_cleanup: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from azure_functions_langgraph.locks import InProcessThreadLock
    from azure_functions_langgraph.observability import new_run_context
    from azure_functions_langgraph.streaming import _sse_event_stream

    class Observer(RecordingObserver):
        def on_run_failed(self, ctx: RunContext, error: BaseException) -> None:
            raise RuntimeError("observer failed")

    class Graph:
        async def astream(self, input: Any, *, context: Any, **kwargs: Any) -> Any:
            try:
                if during_cleanup:
                    yield {}
                    yield {}
            finally:
                try:
                    raise RuntimeError("cancel-observer-canary")
                except RuntimeError as exc:
                    raise asyncio.CancelledError from exc

    stream = _sse_event_stream(
        graph=Graph(),
        graph_name="agent",
        input_={},
        config={},
        stream_mode="values",
        version_kwargs={"context": Dependencies(lambda value: value)},
        thread_id=None,
        lock_token=None,
        thread_lock=InProcessThreadLock(),
        observer=Observer(),
        ctx=new_run_context("agent", "stream"),
        max_stream_events=1,
        async_mode=True,
    )
    caplog.set_level(logging.DEBUG)
    with pytest.raises(asyncio.CancelledError) as raised:
        async for _ in stream:
            pass
    assert "cancel-observer-canary" not in caplog.text + "".join(
        traceback.format_exception(raised.value)
    )


@pytest.mark.parametrize(
    ("source", "surface", "async_mode"),
    [("factory", "classic", False), ("factory", "asgi", True), ("graph", "asgi", True)],
)
async def test_factory_and_asgi_cancellation_hide_application_exception_chain(
    source: str, surface: str, async_mode: bool
) -> None:
    scenario = Scenario(surface, "invoke", async_mode)

    def cancelled(*args: Any, context: Any = None, **kwargs: Any) -> Any:
        try:
            raise RuntimeError("invoke-cancel-context-canary")
        except RuntimeError as exc:
            raise asyncio.CancelledError("cancellation-context-canary") from exc

    async def acancelled(*args: Any, context: Any = None, **kwargs: Any) -> Any:
        return cancelled(*args, context=context, **kwargs)

    if source == "graph":
        scenario.graph.ainvoke = acancelled
    factory = cancelled if source == "factory" else lambda ctx: Dependencies(lambda value: value)
    with pytest.raises(asyncio.CancelledError) as raised:
        await scenario.run(factory)
    assert "context-canary" not in "".join(traceback.format_exception(raised.value))


@pytest.mark.parametrize(
    ("error_type", "setup_fails"),
    [(RuntimeError, False), (asyncio.CancelledError, False), (RuntimeError, True)],
)
async def test_asgi_stream_release_failure_after_exhaustion_is_sanitized(
    error_type: type[BaseException],
    setup_fails: bool,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario = Scenario("asgi", "stream", True)
    release = scenario.lock.release

    def fail_release(graph_name: str, thread_id: str, token: str) -> None:
        release(graph_name, thread_id, token)
        raise error_type("exhausted-release-context-canary")

    def fail_guard(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("guard-context-canary")

    if setup_fails:
        monkeypatch.setattr("azure_functions_langgraph.streaming.guard_run_config", fail_guard)
    monkeypatch.setattr(scenario.lock, "release", fail_release)
    with pytest.raises(error_type) as raised:
        await scenario.run(lambda ctx: Dependencies(lambda value: value))
    assert "context-canary" not in caplog.text + "".join(
        traceback.format_exception(raised.value)
    ) + repr(scenario.observer.failures)
    assert scenario.observer.failures


@pytest.mark.parametrize("async_mode", [False, True])
async def test_classic_lock_acquisition_failure_hides_factory_output(
    async_mode: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    scenario = Scenario("classic", "invoke", async_mode)
    dependency = Dependencies(lambda value: value)

    class Observer(RecordingObserver):
        def on_run_started(self, ctx: RunContext) -> None:
            raise RuntimeError("observer failed")

    scenario.observer = Observer()

    def acquire(*args: Any, **kwargs: Any) -> str:
        raise RuntimeError(dependency.secret)

    monkeypatch.setattr(scenario.lock, "acquire", acquire)
    status, body = await scenario.run(lambda ctx: dependency)
    assert status == 500
    assert scenario.observer.failures
    assert dependency.secret not in body.decode() + caplog.text + repr(scenario.observer.failures)


@pytest.mark.parametrize("endpoint", ["invoke", "stream"])
@pytest.mark.parametrize("async_mode", [False, True])
async def test_classic_cancelled_graph_and_release_failure_do_not_leak_context(
    endpoint: str,
    async_mode: bool,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = Scenario("classic", endpoint, async_mode)
    release = scenario.lock.release

    def fail_release(graph_name: str, thread_id: str, token: str) -> None:
        release(graph_name, thread_id, token)
        raise RuntimeError("release failed")

    def cancelled(input: Any, *, context: Any, **kwargs: Any) -> Any:
        try:
            raise RuntimeError("release-context-canary")
        except RuntimeError as exc:
            raise asyncio.CancelledError from exc

    async def acancelled(input: Any, *, context: Any, **kwargs: Any) -> Any:
        return cancelled(input, context=context, **kwargs)

    async def astream(input: Any, *, context: Any, **kwargs: Any) -> Any:
        yield cancelled(input, context=context, **kwargs)

    scenario.graph.invoke = scenario.graph.stream = cancelled
    scenario.graph.ainvoke, scenario.graph.astream = acancelled, astream
    monkeypatch.setattr(scenario.lock, "release", fail_release)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(asyncio.CancelledError):
        await scenario.run(lambda ctx: Dependencies(lambda value: value))
    assert "release-context-canary" not in caplog.text


@pytest.mark.parametrize("surface", ["classic", "asgi"])
@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("lookup_raises", [False, True])
async def test_iterator_close_error_cannot_replace_cancellation(
    surface: str,
    async_mode: bool,
    lookup_raises: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Iterator:
        def __iter__(self) -> Any:
            return self

        def __next__(self) -> Any:
            raise asyncio.CancelledError

        def __aiter__(self) -> Any:
            return self

        async def __anext__(self) -> Any:
            raise asyncio.CancelledError

        @property
        def close(self) -> Callable[[], None]:
            if lookup_raises:
                raise RuntimeError("close-cancel-context-canary")
            return self._close

        @property
        def aclose(self) -> Callable[[], Any]:
            if lookup_raises:
                raise RuntimeError("close-cancel-context-canary")
            return self._aclose

        def _close(self) -> None:
            raise RuntimeError("close-cancel-context-canary")

        async def _aclose(self) -> None:
            self._close()

    def stream(input: Any, *, context: Any, **kwargs: Any) -> Any:
        return Iterator()

    scenario = Scenario(surface, "stream", async_mode)
    scenario.graph.stream = scenario.graph.astream = stream
    caplog.set_level(logging.DEBUG)
    with pytest.raises(asyncio.CancelledError):
        await scenario.run(lambda ctx: Dependencies(lambda value: value))
    assert "close-cancel-context-canary" not in caplog.text


@pytest.mark.parametrize("endpoint", ["invoke", "stream"])
async def test_retained_observer_cancellation_is_unmutated_by_propagation(endpoint: str) -> None:
    # Given a classic async run whose graph is cancelled with a canary message.
    scenario = Scenario("classic", endpoint, True)

    async def cancelled(*args: Any, context: Any = None, **kwargs: Any) -> Any:
        raise asyncio.CancelledError("private-cancellation-canary")
        yield  # pragma: no cover - makes this an async generator for astream

    async def acancelled(*args: Any, context: Any = None, **kwargs: Any) -> Any:
        raise asyncio.CancelledError("private-cancellation-canary")

    scenario.graph.ainvoke = acancelled
    scenario.graph.astream = cancelled

    # When the cancellation unwinds through the handler.
    with pytest.raises(asyncio.CancelledError) as raised:
        await scenario.run(lambda ctx: Dependencies(lambda value: value))

    # Then the one retained observer exception is separate and carries no chain or traceback.
    assert "canary" not in "".join(traceback.format_exception(raised.value))
    (retained,) = scenario.observer.failures
    assert retained is not raised.value
    assert isinstance(retained, asyncio.CancelledError)
    assert (retained.args, retained.__traceback__) == ((), None)
    assert retained.__cause__ is None and retained.__context__ is None
    token = scenario.lock.acquire("agent", "owned")
    assert token is not None
    scenario.lock.release("agent", "owned", token)


@pytest.mark.parametrize("resume", [False, True])
async def test_true_stream_setup_failure_reports_separate_sanitized_error(
    resume: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a true-stream setup that fails with a private canary, for a context run and a resume.
    def failing_setup(*args: Any, **kwargs: Any) -> Any:
        if resume:
            raise RuntimeError("private-cancellation-canary")
        raise GeneratorExit("private-cancellation-canary")

    monkeypatch.setattr("azure_functions_langgraph.streaming.guard_run_config", failing_setup)
    scenario = Scenario("asgi", "stream", True)
    payload: dict[str, Any] = {"config": {"configurable": {"thread_id": "owned"}}}
    payload["command" if resume else "input"] = {"resume": "go"} if resume else {"value": 3}
    factory = None if resume else lambda ctx: Dependencies(lambda value: value)

    # When the setup failure unwinds through response preparation.
    expected = RuntimeError if resume else GeneratorExit
    with pytest.raises(expected) as raised:
        await scenario.run(factory, payload=payload)

    # Then exactly one separate, never-raised, sanitized exception was reported.
    assert "canary" not in "".join(traceback.format_exception(raised.value))
    (retained,) = scenario.observer.failures
    assert retained is not raised.value
    assert "canary" not in "".join(traceback.format_exception(retained))
    assert retained.__traceback__ is None
    assert retained.__cause__ is None and retained.__context__ is None
    if resume:
        assert str(retained) == "Graph execution failed during interrupt resume"
    else:
        assert retained.args == ()
