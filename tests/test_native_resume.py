"""Native invoke resumes real interrupted graphs without interpreting state keys."""

from __future__ import annotations

import inspect
import json
import logging
from typing import Literal, TypedDict

import anyio
import azure.functions as func
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import JsonValue
import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.contracts import InvokeRequest
from azure_functions_langgraph.streaming import StreamingLangGraphApp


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
    app: LangGraphApp | StreamingLangGraphApp, body: dict[str, JsonValue], async_mode: bool
) -> func.HttpResponse:
    request = func.HttpRequest(
        method="POST", url="https://example.test/invoke", body=json.dumps(body).encode()
    )
    app.function_app.functions_bindings = {}
    handler = next(
        function.get_user_function()
        for function in app.function_app.get_functions()
        if function.get_function_name() == "aflg_approval_invoke"
    )
    with anyio.fail_after(10):
        if isinstance(app, StreamingLangGraphApp):
            from tests.test_streaming_app import FakeRequest

            result = await handler(FakeRequest(body))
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
