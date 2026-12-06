"""Native invoke resumes real interrupted graphs without interpreting state keys."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
import dataclasses
import inspect
import json
import logging
import traceback
from typing import Literal, TypedDict

import anyio
import azure.functions as func
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import JsonValue
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._execution_plan import negotiate_version
from azure_functions_langgraph.authorization import AuthorizationContext
from azure_functions_langgraph.contracts import InvokeRequest
from azure_functions_langgraph.streaming import StreamingLangGraphApp
from azure_functions_langgraph.streaming_authorization import StreamingAuthorizationContext


@pytest.fixture(params=[LangGraphApp, StreamingLangGraphApp], ids=["native", "streaming"])
def app(request: pytest.FixtureRequest) -> LangGraphApp | StreamingLangGraphApp:
    if request.param is StreamingLangGraphApp:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    result: LangGraphApp | StreamingLangGraphApp = request.param()
    return result


class ApprovalState(TypedDict):
    status: str


def approval_graph() -> CompiledStateGraph[ApprovalState, None, ApprovalState, ApprovalState]:
    def approve(state: ApprovalState) -> ApprovalState:
        decision = interrupt({"question": "Approve?", "details": [False, 0, {"amount": 5}]})
        return {"status": "approved" if decision else "rejected"}

    builder = StateGraph(ApprovalState)
    builder.add_node("approve", approve)
    builder.add_edge(START, "approve")
    builder.add_edge("approve", END)
    return builder.compile(checkpointer=InMemorySaver())


async def invoke(
    app: LangGraphApp | StreamingLangGraphApp,
    body: dict[str, JsonValue],
    async_mode: bool,
    operation: str = "invoke",
) -> func.HttpResponse:
    request = func.HttpRequest(
        method="POST", url="https://example.test/invoke", body=json.dumps(body).encode()
    )
    app.function_app.functions_bindings = {}
    handler = next(
        function.get_user_function()
        for function in app.function_app.get_functions()
        if function.get_function_name() == f"aflg_approval_{operation}"
    )
    with anyio.fail_after(10):
        if isinstance(app, StreamingLangGraphApp):
            from tests.test_streaming_app import FakeRequest

            result = await handler(FakeRequest(body))
            if hasattr(result, "body_iterator"):
                frames = "".join([frame async for frame in result.body_iterator])
                return func.HttpResponse(body=frames, status_code=result.status_code)
            return func.HttpResponse(body=result.body, status_code=result.status_code)
        response: func.HttpResponse = await handler(request) if async_mode else handler(request)
    return response


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("decision", [True, False, 0, "accepted", {"answer": True}, []])
async def test_resume_completes_interrupted_thread(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, decision: JsonValue
) -> None:
    # Given an independent interrupted thread for every decision.
    graph = approval_graph()
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "decision"}}
    paused = await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode)
    assert paused.status_code == 200

    # When the explicit command answers the interrupt.
    response = await invoke(app, {"command": {"resume": decision}, "config": config}, async_mode)

    # Then upstream truthiness is preserved, including false and zero.
    assert response.status_code == 200
    assert json.loads(response.get_body()) == {
        "output": {"status": "approved" if decision else "rejected"}
    }
    assert graph.get_state({"configurable": {"thread_id": "decision"}}).next == ()


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("version", ["v1", "v2"])
async def test_pause_preserves_structured_interrupt(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, version: Literal["v1", "v2"]
) -> None:
    # Given a real graph whose interrupt carries nested JSON.
    graph = approval_graph()
    method = graph.ainvoke if async_mode else graph.invoke
    supports_v2 = "version" in inspect.signature(method).parameters
    app.register(graph, "approval", async_mode=async_mode)

    # When the registered route pauses the graph.
    response = await invoke(
        app,
        {
            "input": {"status": "pending"},
            "config": {"configurable": {"thread_id": "pause"}},
            "version": version,
        },
        async_mode,
    )

    # On the floor a v2 request must not execute or checkpoint the graph.
    if version == "v2" and not supports_v2:
        assert response.status_code == 422
        assert graph.get_state({"configurable": {"thread_id": "pause"}}).values == {}
        return

    # Then value and identity survive in the version-specific output envelope.
    assert response.status_code == 200
    output = json.loads(response.get_body())["output"]
    key = "interrupts" if version == "v2" else "__interrupt__"
    assert ("__interrupt__" if version == "v2" else "interrupts") not in output
    interrupts = output[key]
    state = output["value"] if version == "v2" else {k: v for k, v in output.items() if k != key}
    assert state == {"status": "pending"}
    saved = graph.get_state({"configurable": {"thread_id": "pause"}}).tasks[0].interrupts[0]
    assert interrupts == [{"value": saved.value, "id": saved.id}]


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"input": None},
        {"input": []},
        {"input": False},
        {"input": {}, "command": {"resume": True}},
        {"command": None},
        {"command": []},
        {"command": True},
        {"command": {}},
        {"command": {"resume": None}},
        {"command": {"resume": True, "update": {}}},
        {"command": {"resume": True}},
        {"command": {"resume": True}, "config": {}},
        {"command": {"resume": True}, "config": {"configurable": {}}},
        {"command": {"resume": True}, "config": {"configurable": {"thread_id": None}}},
    ],
)
async def test_invalid_resume_envelope_is_sanitized_422(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, body: dict[str, JsonValue]
) -> None:
    # Given a checkpointed graph and an invalid transport envelope.
    app.register(approval_graph(), "approval", async_mode=async_mode)

    # When admission parses the request.
    response = await invoke(app, body, async_mode)

    # Then validation exposes locations/types, never submitted values.
    assert response.status_code == 422
    details = json.loads(response.get_body())["detail"]
    assert details
    assert all(set(detail) == {"loc", "type"} for detail in details)


@pytest.mark.parametrize("async_mode", [False, True])
async def test_resume_requires_checkpointer(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    # Given a dictionary-only graph without checkpoint persistence.
    class DictGraph:
        def invoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> dict[str, JsonValue]:
            return input

        async def ainvoke(
            self, input: dict[str, JsonValue], config: dict[str, JsonValue] | None = None
        ) -> dict[str, JsonValue]:
            return input

    app.register(DictGraph(), "approval", async_mode=async_mode)

    # When a command attempts to resume a stateless graph.
    response = await invoke(
        app,
        {"command": {"resume": False}, "config": {"configurable": {"thread_id": "t"}}},
        async_mode,
    )

    # Then it is rejected before execution.
    assert response.status_code == 422


@pytest.mark.parametrize("async_mode", [False, True])
async def test_resume_shaped_input_remains_state(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    # Given an interrupted graph with ordinary dictionary input support.
    app.register(approval_graph(), "approval", async_mode=async_mode)

    # When a state key happens to be named resume.
    response = await invoke(
        app,
        {
            "input": {"status": "pending", "resume": True},
            "config": {"configurable": {"thread_id": "state"}},
        },
        async_mode,
    )

    # Then it pauses rather than answering the interrupt.
    assert response.status_code == 200
    assert json.loads(response.get_body())["output"]["status"] == "pending"


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("limit", ["max_input_depth", "max_input_nodes"])
async def test_resume_payload_obeys_structure_limits(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, limit: str
) -> None:
    setattr(app, limit, 3)
    app.register(approval_graph(), "approval", async_mode=async_mode)

    response = await invoke(
        app,
        {
            "command": {"resume": [[[[1, 2, 3, 4]]]]},
            "config": {"configurable": {"thread_id": "limited"}},
        },
        async_mode,
    )

    assert response.status_code == 400


@pytest.mark.parametrize("async_mode", [False, True])
async def test_command_extra_key_is_redacted_from_response_and_logs(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, caplog: pytest.LogCaptureFixture
) -> None:
    app.register(approval_graph(), "approval", async_mode=async_mode)
    secret = "private-key-name-never-echo"

    with caplog.at_level(logging.DEBUG):
        response = await invoke(
            app,
            {
                "command": {"resume": True, secret: "private-value"},
                "config": {"configurable": {"thread_id": "t"}},
            },
            async_mode,
        )

    assert response.status_code == 422
    assert json.loads(response.get_body())["detail"] == [
        {"loc": ["body", "command"], "type": "extra_forbidden"}
    ]
    assert secret not in response.get_body().decode() + caplog.text
    assert "private-value" not in response.get_body().decode() + caplog.text


@pytest.mark.parametrize("async_mode", [False, True])
async def test_disabled_checkpointer_rejects_resume(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    graph = approval_graph().copy(update={"checkpointer": False})
    app.register(graph, "approval", async_mode=async_mode)

    response = await invoke(
        app,
        {"command": {"resume": False}, "config": {"configurable": {"thread_id": "t"}}},
        async_mode,
    )

    assert response.status_code == 422


@pytest.mark.parametrize("async_mode", [False, True])
async def test_serialized_input_envelope_accepts_null_command(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    app.register(approval_graph(), "approval", async_mode=async_mode)
    body = json.loads(
        InvokeRequest(
            input={"status": "pending"}, config={"configurable": {"thread_id": "roundtrip"}}
        ).model_dump_json()
    )

    response = await invoke(app, body, async_mode)

    assert response.status_code == 200
    assert json.loads(response.get_body())["output"]["status"] == "pending"


@pytest.mark.parametrize("async_mode", [False, True])
async def test_resume_accepts_null_input_alternative(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    app.register(approval_graph(), "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "null-input"}}
    assert (
        await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode)
    ).status_code == 200

    response = await invoke(
        app, {"input": None, "command": {"resume": False}, "config": config}, async_mode
    )

    assert response.status_code == 200
    assert json.loads(response.get_body()) == {"output": {"status": "rejected"}}


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("native_json", [False, True])
async def test_stream_resume_authorization_context_and_checkpoint_identity(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, native_json: bool
) -> None:
    @dataclasses.dataclass(frozen=True)
    class Context:
        tenant: str

    def approve(state: ApprovalState, runtime: Runtime[Context]) -> ApprovalState:
        decision = interrupt({"question": "Approve?", "details": [False, 0]})
        return {"status": f"{runtime.context.tenant}:{'approved' if decision else 'rejected'}"}

    child = (
        StateGraph(ApprovalState, context_schema=Context)
        .add_node("approve", approve)
        .add_edge(START, "approve")
        .compile()
    )
    graph = (
        StateGraph(ApprovalState, context_schema=Context)
        .add_node("nested", child)
        .add_edge(START, "nested")
        .compile(checkpointer=InMemorySaver())
    )
    allowed = True
    factory_calls: list[str | None] = []

    def authorize(context: AuthorizationContext | StreamingAuthorizationContext) -> bool:
        return allowed

    def factory(context: AuthorizationContext | StreamingAuthorizationContext) -> Context:
        factory_calls.append(context.thread_id)
        return Context("trusted-context")

    app.authorize = authorize
    app.register(
        graph, "approval", async_mode=async_mode, native_json=native_json, context_factory=factory
    )
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "stream-decisions"}}
    versions = ["v1", "v2"] if "version" in inspect.signature(graph.stream).parameters else ["v1"]
    for version in versions:
        options: dict[str, JsonValue] = {
            "version": version,
            "stream_mode": ["values", "updates"] if native_json else "updates",
            "subgraphs": native_json,
            "config": config,
        }
        for decision in (True, False):
            kwargs, error = negotiate_version(graph.stream, version, "approval")
            assert error is None
            direct_config: RunnableConfig = {"configurable": {"thread_id": "direct-decisions"}}
            direct_stream = getattr(graph, "stream")
            direct = list(
                direct_stream(
                    {"status": "pending"},
                    direct_config,
                    stream_mode=["values", "updates"] if native_json else "updates",
                    subgraphs=native_json,
                    context=Context("trusted-context"),
                    **kwargs,
                )
            )
            native_interrupt = graph.get_state(direct_config).tasks[0].interrupts[0]
            paused = await invoke(
                app, {"input": {"status": "pending"}, **options}, async_mode, "stream"
            )
            assert paused.status_code == 200
            saved = (
                graph.get_state({"configurable": {"thread_id": "stream-decisions"}})
                .tasks[0]
                .interrupts[0]
            )
            wire = paused.get_body().decode()
            assert saved.id in wire
            assert json.dumps(saved.value) in wire

            def compare_frames(response: func.HttpResponse, direct_json: str) -> None:
                assert response.get_body().endswith(b"event: end\ndata: {}\n\n")
                actual = [
                    json.loads(frame.removeprefix("event: data\ndata: "))
                    for frame in response.get_body().decode().strip().split("\n\n")[:-1]
                ]
                expected = json.loads(direct_json.replace(native_interrupt.id, saved.id))
                for events in (actual, expected):
                    for event in events:
                        namespace = (
                            event["ns"] if version == "v2" else event[0] if native_json else None
                        )
                        if namespace is not None:
                            namespace[:] = [part.split(":")[0] for part in namespace]
                assert actual == expected

            compare_frames(paused, json.dumps(direct, default=dataclasses.asdict))
            before = len(factory_calls)
            allowed = False
            denied = await invoke(
                app, {"command": {"resume": decision}, **options}, async_mode, "stream"
            )
            assert denied.status_code == 403
            assert len(factory_calls) == before
            assert (
                graph.get_state({"configurable": {"thread_id": "stream-decisions"}})
                .tasks[0]
                .interrupts[0]
                .id
                == saved.id
            )
            allowed = True
            resumed = await invoke(
                app,
                {"command": {"resume": {saved.id: decision}}, **options},
                async_mode,
                "stream",
            )
            assert resumed.status_code == 200
            assert b"event: error" not in resumed.get_body()
            assert resumed.get_body().endswith(b"event: end\ndata: {}\n\n")
            direct = list(
                direct_stream(
                    Command(resume={native_interrupt.id: decision}),
                    direct_config,
                    stream_mode=["values", "updates"] if native_json else "updates",
                    subgraphs=native_json,
                    context=Context("trusted-context"),
                    **kwargs,
                )
            )
            compare_frames(resumed, json.dumps(direct, default=dataclasses.asdict))
            assert graph.get_state({"configurable": {"thread_id": "stream-decisions"}}).values == {
                "status": "trusted-context:approved" if decision else "trusted-context:rejected"
            }
            assert graph.get_state({"configurable": {"thread_id": "stream-decisions"}}).next == ()
            assert len(factory_calls) == before + 1


@pytest.mark.parametrize("async_mode", [False, True])
async def test_stream_admission_matches_invoke_before_execution(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool, caplog: pytest.LogCaptureFixture
) -> None:
    graph = approval_graph()
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "stream-admission"}}
    cases: list[dict[str, JsonValue]] = [
        {},
        {"input": None},
        {"input": False},
        {"input": 0},
        {"input": {}, "command": {"resume": False}, "config": config},
        {"command": None},
        {"command": {"resume": None}, "config": config},
        {"command": {"resume": False}},
        {"command": {"resume": False}, "config": {"configurable": {"thread_id": 3}}},
        {"command": {"resume": float("inf")}, "config": config},
    ]
    for key in ("update", "goto", "graph", "private-map-key"):
        cases.append({"command": {"resume": False, key: "secret-answer"}, "config": config})
    with caplog.at_level(logging.DEBUG):
        for payload in cases:
            expected = await invoke(app, payload, async_mode)
            actual = await invoke(app, payload, async_mode, "stream")
            assert actual.status_code == expected.status_code
            assert actual.status_code in (400, 422)
            assert (
                json.loads(actual.get_body())["detail"] == json.loads(expected.get_body())["detail"]
            )
    assert "secret-answer" not in caplog.text
    assert "private-map-key" not in caplog.text
    assert graph.get_state({"configurable": {"thread_id": "stream-admission"}}).values == {}
    graph.checkpointer = False
    disabled = await invoke(
        app, {"command": {"resume": False}, "config": config}, async_mode, "stream"
    )
    assert disabled.status_code == 422


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("cancel", [None, asyncio.CancelledError, GeneratorExit])
async def test_stream_resume_failure_redacts_answer_without_context(
    app: LangGraphApp | StreamingLangGraphApp,
    async_mode: bool,
    caplog: pytest.LogCaptureFixture,
    cancel: type[BaseException] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.runtime_context_support import RecordingObserver

    def fail(state: ApprovalState) -> ApprovalState:
        answer = interrupt({"question": "Answer?"})
        raise ValueError(answer)

    graph = (
        StateGraph(ApprovalState)
        .add_node("fail", fail)
        .add_edge(START, "fail")
        .compile(checkpointer=InMemorySaver())
    )
    observer = RecordingObserver()
    app.observer = observer
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "redacted-resume"}}
    await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode, "stream")
    secret = "resume-answer-secret-canary"
    if cancel:

        def cancel_stream(
            input: Command[str], config: RunnableConfig, stream_mode: str
        ) -> Iterator[JsonValue]:
            if cancel is None:
                raise AssertionError("cancellation fixture requires an exception type")
            raise cancel(input.resume)

        monkeypatch.setattr(graph, "astream" if async_mode else "stream", cancel_stream)
        with pytest.raises(cancel) as cancelled:
            await invoke(
                app, {"command": {"resume": secret}, "config": config}, async_mode, "stream"
            )
        assert secret not in str(cancelled.value)
        assert cancelled.value.__suppress_context__
        assert secret not in caplog.text
        return
    with caplog.at_level(logging.DEBUG):
        response = await invoke(
            app, {"command": {"resume": secret}, "config": config}, async_mode, "stream"
        )
    assert response.status_code == 200
    assert b"event: error" in response.get_body()
    assert response.get_body().endswith(b"event: end\ndata: {}\n\n")
    assert secret not in response.get_body().decode() + caplog.text
    assert len(observer.failures) == 1
    error = observer.failures[0]
    assert str(error) == "Graph execution failed during interrupt resume"
    assert error.__traceback__ is None
    assert error.__cause__ is None
    assert error.__context__ is None


@pytest.mark.parametrize("async_mode", [False, True])
async def test_stream_resume_stops_before_execution_on_known_ownership_loss(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    from tests.ownership_guard_support import GuardableLock

    graph = approval_graph()
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "lost-before-resume"}}
    await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode, "stream")
    lock = GuardableLock(trip_on=1)
    app.thread_lock = lock
    app._function_app = None
    response = await invoke(
        app, {"command": {"resume": True}, "config": config}, async_mode, "stream"
    )
    assert b"event: error" in response.get_body()
    assert b"event: data" not in response.get_body()
    assert graph.get_state({"configurable": {"thread_id": "lost-before-resume"}}).values == {
        "status": "pending"
    }
    assert lock.released == lock.acquired
    assert len(lock.acquired) == 1


@pytest.mark.parametrize("async_mode", [False, True])
async def test_invoke_resume_stops_before_execution_on_known_ownership_loss(
    app: LangGraphApp | StreamingLangGraphApp, async_mode: bool
) -> None:
    from tests.ownership_guard_support import GuardableLock

    graph = approval_graph()
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "lost-before-invoke-resume"}}
    await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode, "invoke")
    lock = GuardableLock(trip_on=1)
    app.thread_lock = lock
    app._function_app = None
    response = await invoke(
        app, {"command": {"resume": True}, "config": config}, async_mode, "invoke"
    )
    assert response.status_code == 500
    assert graph.get_state({"configurable": {"thread_id": "lost-before-invoke-resume"}}).values == {
        "status": "pending"
    }
    assert lock.released == lock.acquired
    assert len(lock.acquired) == 1


@pytest.mark.parametrize("async_mode", [False, True])
async def test_invoke_resume_failure_redacts_answer_without_context(
    app: LangGraphApp | StreamingLangGraphApp,
    async_mode: bool,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.runtime_context_support import RecordingObserver

    graph = approval_graph()
    observer = RecordingObserver()
    app.observer = observer
    app.register(graph, "approval", async_mode=async_mode)
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "redacted-invoke-resume"}}
    await invoke(app, {"input": {"status": "pending"}, "config": config}, async_mode)

    def fail(input: Command[str], config: RunnableConfig) -> JsonValue:
        raise RuntimeError("ANSWER=" + str(input.resume))

    async def afail(input: Command[str], config: RunnableConfig) -> JsonValue:
        raise RuntimeError("ANSWER=" + str(input.resume))

    monkeypatch.setattr(graph, "ainvoke" if async_mode else "invoke", afail if async_mode else fail)
    secret = "RESUME_CANARY"
    with caplog.at_level(logging.DEBUG):
        response = await invoke(app, {"command": {"resume": secret}, "config": config}, async_mode)
    assert response.status_code == 500
    rendered = "".join(
        record.getMessage()
        + "".join(traceback.format_exception(*record.exc_info) if record.exc_info else "")
        for record in caplog.records
    )
    assert secret not in response.get_body().decode() + caplog.text + rendered
    assert len(observer.failures) == 1
    error = observer.failures[0]
    assert secret not in "".join(traceback.format_exception(error))
    assert str(error) == "Graph execution failed during interrupt resume"
