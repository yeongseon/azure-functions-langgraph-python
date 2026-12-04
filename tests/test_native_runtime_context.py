"""Runtime dependencies stay server-owned across each distinct dispatch path."""

from __future__ import annotations

import inspect
import json
import logging
from typing import Any

import pytest

from azure_functions_langgraph.authorization import AuthorizationAction, AuthorizationContext
from tests.runtime_context_support import Dependencies, Scenario


@pytest.fixture(
    params=[
        ("classic", "invoke", False),
        ("classic", "stream", False),
        ("classic", "invoke", True),
        ("classic", "stream", True),
        ("asgi", "invoke", False),
        ("asgi", "stream", False),
        ("asgi", "invoke", True),
        ("asgi", "stream", True),
    ]
)
def scenario(request: pytest.FixtureRequest) -> Scenario:
    return Scenario(*request.param)


async def test_context_matches_direct_graph_after_authorization_before_lock(
    scenario: Scenario, caplog: pytest.LogCaptureFixture
) -> None:
    # Given a typed, non-JSON dependency and a real checkpointed graph.
    dependency = Dependencies(lambda value: value * 7)
    expected = scenario.graph.invoke(
        {"value": 3}, {"configurable": {"thread_id": "direct"}}, context=dependency
    )
    scenario.seen.clear()
    calls: list[Any] = []
    authorized: list[Any] = []

    def authorize(ctx: Any) -> bool:
        authorized.append(ctx)
        return bool(ctx.thread_id == "owned")

    def factory(ctx: Any) -> Dependencies:
        assert authorized == [ctx]
        assert scenario.lock.attempts == 0
        calls.append(ctx)
        return dependency

    async def async_factory(ctx: Any) -> Dependencies:
        return factory(ctx)

    caplog.set_level(logging.DEBUG)
    # When invoking the registered route (including consuming the ASGI body).
    status, body = await scenario.run(
        async_factory if scenario.async_mode or scenario.surface == "asgi" else factory,
        authorize=authorize,
    )
    # Then execution sees the original object exactly once, with direct parity.
    assert status == 200
    if scenario.endpoint == "invoke":
        assert json.loads(body)["output"] == expected == {"value": 21}
    else:
        assert body == (
            b'event: data\ndata: {"value": 3}\n\n'
            b'event: data\ndata: {"value": 21}\n\n'
            b"event: end\ndata: {}\n\n"
        )
        if scenario.surface == "asgi":
            assert [m["body"] for m in scenario.messages if m.get("body")] == [
                b'event: data\ndata: {"value": 3}\n\n',
                b'event: data\ndata: {"value": 21}\n\n',
                b"event: end\ndata: {}\n\n",
            ]
            assert scenario.messages[-1] == {
                "type": "http.response.body",
                "body": b"",
                "more_body": False,
            }
    assert scenario.seen == [dependency]
    assert scenario.seen[0] is dependency
    assert len(calls) == 1
    assert calls[0] is authorized[0]
    assert calls[0].request is scenario.request
    assert calls[0].action == AuthorizationAction.RUN
    assert calls[0].graph_name == "agent"
    if scenario.surface == "classic":
        assert isinstance(calls[0], AuthorizationContext)
    else:
        from azure_functions_langgraph.streaming_authorization import StreamingAuthorizationContext

        assert isinstance(calls[0], StreamingAuthorizationContext)
    assert scenario.lock.attempts == 1
    for runtimes in scenario.saver.received.values():
        assert runtimes
        assert all(runtime.context is dependency for runtime in runtimes)
    assert dependency.secret not in repr(
        (scenario.saver.storage, scenario.saver.blobs, scenario.saver.writes)
    )
    checkpoint = scenario.saver.get_tuple({"configurable": {"thread_id": "owned"}})
    assert checkpoint is not None
    evidence = repr(checkpoint) + body.decode() + repr([r.__dict__ for r in caplog.records])
    assert dependency.secret not in evidence


@pytest.mark.parametrize("rejection", ["denied", "invalid_thread", "client_context"])
async def test_rejected_request_never_resolves_factory(scenario: Scenario, rejection: str) -> None:
    # Given a factory whose execution is observable.
    calls: list[Any] = []
    payload: dict[str, Any] = {
        "input": {"value": 3},
        "config": {"configurable": {"thread_id": "owned"}},
    }
    if rejection == "invalid_thread":
        payload["config"]["configurable"]["thread_id"] = "invalid\nthread"
    if rejection == "client_context":
        payload["context"] = "client-secret"
    # When admission fails before execution.
    status, body = await scenario.run(
        calls.append, authorize=lambda ctx: rejection != "denied", payload=payload
    )
    # Then neither dependencies nor checkpoint/graph work are touched.
    assert status == {"denied": 403, "invalid_thread": 400, "client_context": 422}[rejection]
    assert calls == scenario.seen == []
    assert scenario.lock.attempts == 0
    assert b"client-secret" not in body


async def test_unsupported_valid_version_precedes_factory(scenario: Scenario) -> None:
    def selected(
        input: Any, config: Any = None, *, context: Any = None, stream_mode: str = "values"
    ) -> Any:
        pytest.fail("unsupported version must not execute the selected method")

    method_name = ("a" if scenario.async_mode else "") + scenario.endpoint
    setattr(scenario.graph, method_name, selected)
    calls: list[Any] = []
    status, body = await scenario.run(
        calls.append,
        payload={
            "input": {"value": 3},
            "config": {"configurable": {"thread_id": "owned"}},
            "version": "v2",
        },
    )
    assert status == 422
    assert "version" in json.loads(body)["detail"]
    assert calls == []
    assert scenario.lock.attempts == 0


async def test_factory_exception_is_sanitized_before_graph_or_lock(
    scenario: Scenario, caplog: pytest.LogCaptureFixture
) -> None:
    # Given a failure carrying an application secret.
    calls: list[Any] = []

    def factory(ctx: Any) -> Dependencies:
        calls.append(ctx)
        raise RuntimeError("factory-exception-secret")

    async def async_factory(ctx: Any) -> Dependencies:
        return factory(ctx)

    caplog.set_level(logging.DEBUG)
    # When the synchronous call or awaited result raises.
    status, body = await scenario.run(
        async_factory if scenario.async_mode or scenario.surface == "asgi" else factory
    )
    # Then even ASGI streams return JSON before SSE headers, without exception telemetry.
    assert status == 500
    assert json.loads(body)["detail"] == "Runtime context factory failed"
    assert len(calls) == 1
    assert scenario.seen == []
    assert scenario.lock.attempts == 0
    assert "factory-exception-secret" not in body.decode() + repr(
        [record.__dict__ for record in caplog.records]
    )


@pytest.mark.parametrize("configured", [False, True])
async def test_selected_method_requires_explicit_keyword_only_when_configured(
    scenario: Scenario, configured: bool
) -> None:
    # Given a protocol graph which would silently swallow unknown kwargs.
    calls: list[dict[str, Any]] = []

    class Graph:
        def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> dict[str, int]:
            calls.append(kwargs)
            return {"value": 9}

        async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> dict[str, int]:
            return self.invoke(input, config, **kwargs)

        def stream(
            self, input: Any, config: Any = None, stream_mode: str = "values", **kwargs: Any
        ) -> Any:
            yield self.invoke(input, config, **kwargs)

        async def astream(
            self, input: Any, config: Any = None, stream_mode: str = "values", **kwargs: Any
        ) -> Any:
            yield self.invoke(input, config, **kwargs)

    scenario.graph = Graph()
    factory_calls: list[Any] = []
    # When requesting context or preserving the no-factory default.
    status, _ = await scenario.run(factory_calls.append if configured else None)
    # Then unsupported methods fail before factory/execution; defaults omit context entirely.
    assert status == (422 if configured else 200)
    assert calls == ([] if configured else [{}])
    assert factory_calls == []


@pytest.mark.parametrize("endpoint", ["invoke", "stream"])
@pytest.mark.parametrize("kind", ["function", "callable", "returned"])
async def test_sync_route_rejects_async_factory_without_running_it(
    endpoint: str, kind: str
) -> None:
    # Given async functions, callable instances, and a sync function returning a coroutine.
    scenario = Scenario("classic", endpoint, False)
    executions: list[str] = []

    async def factory(ctx: Any) -> Dependencies:
        executions.append("awaited")
        return Dependencies(lambda value: value)

    class Factory:
        async def __call__(self, ctx: Any) -> Dependencies:
            return await factory(ctx)

    returned = factory(None)
    factories = {"function": factory, "callable": Factory(), "returned": lambda ctx: returned}
    try:
        # When the sync route admits the factory.
        status, body = await scenario.run(factories[kind])
        # Then no new loop or graph work occurs, and owned coroutines are closed.
        assert status == 500
        assert "synchronous" in json.loads(body)["detail"]
        assert executions == []
        assert scenario.seen == []
        assert scenario.lock.attempts == 0
        if kind == "returned":
            assert inspect.getcoroutinestate(returned) == inspect.CORO_CLOSED
    finally:
        returned.close()
