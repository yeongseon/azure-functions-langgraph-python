"""Runtime dependencies stay server-owned across each distinct dispatch path."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
import inspect
import json
import logging
from typing import Any

import pytest

from azure_functions_langgraph.authorization import AuthorizationAction, AuthorizationContext
from tests.runtime_context_support import Dependencies, Scenario


@pytest.mark.parametrize(
    "surface,async_mode", [("classic", False), ("classic", True), ("asgi", False), ("asgi", True)]
)
async def test_multi_mode_subgraphs_with_required_typed_context(
    surface: str, async_mode: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a real graph behind a selected method requiring keyword-only typed context.
    scenario = Scenario(surface, "stream", async_mode)
    dependency = Dependencies(lambda value: value * 7)
    original_stream, original_astream = scenario.graph.stream, scenario.graph.astream
    expected = list(
        original_stream(
            {"value": 3},
            {"configurable": {"thread_id": "direct"}},
            context=dependency,
            stream_mode=["updates", "values"],
            subgraphs=True,
        )
    )
    scenario.seen.clear()

    def stream(
        input: Any,
        config: Any,
        *,
        stream_mode: str | list[str],
        subgraphs: bool,
        context: Dependencies,
    ) -> Iterator[Any]:
        assert context is dependency
        yield from original_stream(
            input, config, stream_mode=stream_mode, subgraphs=subgraphs, context=context
        )

    async def astream(
        input: Any,
        config: Any,
        *,
        stream_mode: str | list[str],
        subgraphs: bool,
        context: Dependencies,
    ) -> AsyncIterator[Any]:
        assert context is dependency
        async for event in original_astream(
            input, config, stream_mode=stream_mode, subgraphs=subgraphs, context=context
        ):
            yield event

    monkeypatch.setattr(scenario.graph, "stream", stream)
    monkeypatch.setattr(scenario.graph, "astream", astream)
    factory_calls: list[object] = []

    def factory(authorization: object) -> Dependencies:
        assert scenario.lock.attempts == 0
        factory_calls.append(authorization)
        return dependency

    # When list mode and subgraphs are requested together through the registered route.
    status, body = await scenario.run(
        factory,
        payload={
            "input": {"value": 3},
            "config": {"configurable": {"thread_id": "owned"}},
            "stream_mode": ["updates", "values"],
            "subgraphs": True,
        },
    )
    # Then preflight leaves room for context and execution preserves the upstream tuple shapes.
    assert status == 200
    frames = body.decode().strip().split("\n\n")
    assert frames[-1] == "event: end\ndata: {}"
    assert [
        json.loads(frame.removeprefix("event: data\ndata: ")) for frame in frames[:-1]
    ] == json.loads(json.dumps(expected))
    assert scenario.seen == [dependency]
    assert len(factory_calls) == 1


@pytest.mark.parametrize(
    "surface,async_mode", [("classic", False), ("classic", True), ("asgi", False), ("asgi", True)]
)
async def test_rejected_upstream_mode_is_not_observed(
    surface: str, async_mode: bool, caplog: pytest.LogCaptureFixture
) -> None:
    # Given an arbitrary secret in an unsupported upstream mode string.
    scenario = Scenario(surface, "stream", async_mode)
    caplog.set_level(logging.DEBUG)
    # When admission rejects it, then neither execution nor logs receive that mode.
    status, body = await scenario.run(
        None,
        payload={
            "input": {"value": 3},
            "config": {"configurable": {"thread_id": "owned"}},
            "stream_mode": "rejected-mode-secret-canary",
        },
    )
    assert status == 422
    assert scenario.seen == []
    assert scenario.lock.attempts == 0
    assert "rejected-mode-secret-canary" not in body.decode() + repr(
        [record.__dict__ for record in caplog.records]
    )


@pytest.mark.parametrize("surface,async_mode", [("classic", False), ("asgi", True)])
async def test_accepted_custom_mode_remains_observed(
    surface: str,
    async_mode: bool,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = Scenario(surface, "stream", async_mode)

    def stream(input: object, config: object, stream_mode: str) -> Iterator[dict[str, str]]:
        yield {"mode": stream_mode}

    async def astream(
        input: object, config: object, stream_mode: str
    ) -> AsyncIterator[dict[str, str]]:
        yield {"mode": stream_mode}

    monkeypatch.setattr(scenario.graph, "stream", stream)
    monkeypatch.setattr(scenario.graph, "astream", astream)
    caplog.set_level(logging.INFO)
    status, body = await scenario.run(
        None,
        payload={
            "input": {},
            "config": {"configurable": {"thread_id": "owned"}},
            "stream_mode": "custom-protocol-mode",
        },
    )
    assert status == 200
    assert (
        body == b'event: data\ndata: {"mode": "custom-protocol-mode"}\n\nevent: end\ndata: {}\n\n'
    )
    observed = [
        record.__dict__["langgraph_run"]
        for record in caplog.records
        if "langgraph_run" in record.__dict__
    ]
    assert [fields["status"] for fields in observed] == ["started", "completed"]
    assert all(fields["stream_mode"] == "custom-protocol-mode" for fields in observed)


@pytest.mark.parametrize(
    "surface,async_mode", [("classic", False), ("classic", True), ("asgi", False), ("asgi", True)]
)
async def test_stream_without_context_parameter_preserves_context_rejection(
    surface: str,
    async_mode: bool,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scenario = Scenario(surface, "stream", async_mode)

    def selected(input: object, config: object, stream_mode: str) -> None:
        pytest.fail("unsupported context must reject before execution")

    monkeypatch.setattr(scenario.graph, "astream" if async_mode else "stream", selected)
    caplog.set_level(logging.INFO)
    calls: list[object] = []
    status, body = await scenario.run(calls.append)
    assert status == 422
    assert json.loads(body)["detail"] == "Selected graph method does not support runtime context"
    observed = [
        record.__dict__["langgraph_run"]
        for record in caplog.records
        if "langgraph_run" in record.__dict__
    ]
    assert len(observed) == 1
    assert observed[0]["reason"] == "runtime_context_failed"
    assert calls == []
    assert scenario.lock.attempts == 0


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
