"""Failure-boundary regressions for server-owned dependencies."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
import gc
import inspect
import json
import logging
import sys
import traceback
import types
from typing import Any

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel
import pytest

from tests.runtime_context_support import Dependencies, Scenario, State
from tests.test_native_runtime_context import scenario as scenario


async def test_invalid_context_schema_hides_values_from_telemetry(
    scenario: Scenario, caplog: pytest.LogCaptureFixture
) -> None:
    # Given a real upstream validation failure before any node executes.
    class Context(BaseModel):
        port: int

    builder = StateGraph(State, context_schema=Context)
    builder.add_node("node", lambda state: pytest.fail("invalid context reached node"))
    builder.add_edge(START, "node")
    builder.add_edge("node", END)
    scenario.graph = builder.compile(checkpointer=scenario.saver)
    caplog.set_level(logging.DEBUG)

    # When the factory returns a value that cannot satisfy the upstream schema.
    status, body = await scenario.run(lambda ctx: {"port": "server-context-canary"})

    # Then the HTTP failure, logs and observer exception retain no secret or traceback.
    assert status == (200 if scenario.endpoint == "stream" else 500)
    assert scenario.observer.failures
    evidence = body.decode() + caplog.text + repr([r.__dict__ for r in caplog.records])
    for error in scenario.observer.failures:
        evidence += repr(error) + "".join(traceback.format_exception(error))
        assert error.__traceback__ is None
        assert error.__context__ is None
        assert error.__cause__ is None
    assert "server-context-canary" not in evidence


@pytest.mark.parametrize("state", ["failed", "failed_task", "pending", "cancelled"])
async def test_sync_factory_future_is_disposed_without_loop_error(state: str) -> None:
    # Given an asyncio Future, which must not be driven by a synchronous route.
    loop = asyncio.get_running_loop()
    failures: list[dict[str, Any]] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda loop, context: failures.append(context))
    future: asyncio.Future[Dependencies] = loop.create_future()
    if state == "failed_task":

        async def fail() -> Dependencies:
            raise RuntimeError("future-context-canary")

        future = asyncio.create_task(fail())
        await asyncio.sleep(0)
    if state == "failed":
        future.set_exception(RuntimeError("future-context-canary"))
    if state == "cancelled":
        future.cancel()
    try:
        # When the factory transfers its result to the adapter.
        status, _ = await Scenario("classic", "invoke", False).run(
            lambda ctx, result=future: result
        )
        assert status == 500
        if state == "pending":
            await asyncio.sleep(0)
            assert future.cancelled()
        del future
        gc.collect()
        # Then no unhandled exception escapes to the loop's error handler.
        assert failures == []
    finally:
        loop.set_exception_handler(previous)


@pytest.mark.parametrize("version", [None, "v2"])
async def test_signature_property_failure_is_sanitized_rejection(
    scenario: Scenario, version: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    # Given a callable whose introspection executes application code.
    class Opaque:
        @property
        def __signature__(self) -> inspect.Signature:
            raise RuntimeError("signature-context-canary")

        def __call__(self, input: Any, **kwargs: Any) -> Any:
            pytest.fail("uninspectable method executed")

    setattr(scenario.graph, ("a" if scenario.async_mode else "") + scenario.endpoint, Opaque())
    calls: list[Any] = []
    # When selecting that method with a context factory.
    status, body = await scenario.run(
        calls.append,
        payload={
            "input": {"value": 3},
            "config": {"configurable": {"thread_id": "owned"}},
            "version": version,
        },
    )
    # Then the documented unavailable-capability response replaces the raw exception.
    assert status == 422
    assert calls == []
    assert "signature-context-canary" not in body.decode() + caplog.text


async def test_client_context_error_identifies_field(scenario: Scenario) -> None:
    # Given an explicit null context, indistinguishable from absence by value alone.
    status, body = await scenario.run(None, payload={"input": {"value": 3}, "context": None})
    # Then rejection identifies the prohibited field, without echoing values.
    assert status == 422
    assert json.loads(body)["detail"] == [{"loc": ["context"], "type": "extra_forbidden"}]


async def test_lock_contention_factory_order(scenario: Scenario) -> None:
    # Given an already-owned thread and an observable factory.
    token = scenario.lock.acquire("agent", "owned")
    assert token is not None
    calls: list[Any] = []
    try:
        # When a second request reaches the lock.
        status, _ = await scenario.run(calls.append)
        # Then pre-lock resolution is explicit: contention cannot roll back factory work.
        assert status == 409
        assert len(calls) == 1
        assert scenario.seen == []
    finally:
        scenario.lock.release("agent", "owned", token)


@pytest.mark.parametrize("surface", ["classic", "asgi"])
async def test_resume_limit_precedes_context(surface: str) -> None:
    status, body = await Scenario(surface, "invoke", False).run(
        None, payload={"command": {"resume": [0] * 10001}, "context": None}
    )
    assert status == 400
    assert b"maximum node count" in body


async def test_async_factory_foreign_loop_task_is_cancelled_and_consumed() -> None:
    loop = asyncio.new_event_loop()
    failures: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda loop, context: failures.append(context))

    async def pending() -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            raise RuntimeError("foreign-loop-context-canary")

    task = loop.create_task(pending())
    await asyncio.to_thread(loop.run_until_complete, asyncio.sleep(0))
    try:
        status, body = await Scenario("classic", "invoke", True).run(
            lambda ctx, result=task: result
        )
        assert status == 500
        assert "foreign-loop-context-canary" not in body.decode()
        assert task.cancelling() == 1
        # Drain the owning loop without awaiting/retrieving the rejected task's exception.
        await asyncio.to_thread(loop.run_until_complete, asyncio.sleep(0))
        assert task.done()
        del task
        gc.collect()
        assert failures == []
    finally:
        loop.close()


async def test_sync_factory_closes_started_generator_coroutine(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Given a generator-based coroutine whose finalizer raises application data.
    unraisable: list[Any] = []
    closed: list[bool] = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)

    @types.coroutine
    def dependency() -> Generator[None, None, None]:
        try:
            yield
        finally:
            closed.append(True)
            raise RuntimeError("generator-context-canary")

    def factory(ctx: Any) -> Any:
        result = dependency()
        assert inspect.isgenerator(result)
        next(result)
        return result

    # When a synchronous route rejects the awaitable.
    status, body = await Scenario("classic", "invoke", False).run(factory)
    gc.collect()

    # Then the adapter closed it under its sanitized exception boundary, not at GC.
    assert status == 500
    assert closed == [True]
    assert unraisable == []
    assert "generator-context-canary" not in body.decode() + caplog.text
