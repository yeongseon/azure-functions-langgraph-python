from __future__ import annotations

from collections.abc import Callable, Iterator
from functools import wraps
import importlib
from inspect import signature
import json
from types import ModuleType

import azure.functions as func
from langgraph.types import Command
from pydantic import BaseModel, JsonValue
import pytest

from azure_functions_langgraph import LangGraphApp
from tests.test_parity_functional_task import functional as functional
from tests.test_parity_interrupt_resume import approval as approval


@pytest.mark.parametrize("scenario", ["interrupt", "functional"])
@pytest.mark.parametrize("corruption", ["unterminated", "null-error", "unicode-separator"])
def test_incomplete_stream_cannot_certify_evidence(
    approval: ModuleType,
    functional: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    corruption: str,
) -> None:
    # Given a real handler with only framing or the resume error payload corrupted.
    module = approval if scenario == "interrupt" else functional
    call = module.handler_transport()
    monkeypatch.setattr(approval, "native_blocker", lambda: approval.V3_UNSUPPORTED)
    monkeypatch.setattr(approval, "version", lambda name: "1.0.0")

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if (
            operation == "stream"
            and status == 200
            and (
                (scenario == "functional" and "input" in payload and payload["input"] is None)
                or (scenario == "interrupt" and "command" in payload)
            )
        ):
            if corruption == "unicode-separator":
                return status, body.replace("\ndata:", "\u2028data:")
            body = (
                body.rstrip("\n")
                if corruption == "unterminated"
                else ("event: error\ndata: null\n\nevent: end\ndata: {}\n\n")
            )
        return status, body

    # When evidence is generated, then malformed SSE fails without erasing the v3 blocker.
    evidence = module.run(corrupt)
    assert evidence.diagnostics["streams"]["outcome"] == "fail"
    comparison = "v1:continuation" if scenario == "functional" else "v1:True:resume"
    assert evidence.diagnostics["streams"]["comparisons"][comparison] is False
    if scenario == "interrupt":
        assert evidence.outcome == "blocked"
        assert evidence.blocked_reason == approval.V3_UNSUPPORTED


@pytest.mark.parametrize("scenario", ["interrupt", "functional"])
def test_adapter_version_rejection_is_not_the_upstream_oracle(
    approval: ModuleType, functional: ModuleType, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    # Given an upstream capable of v2 and a regressed adapter that rejects it.
    module = approval if scenario == "interrupt" else functional
    graph = (
        approval.load_graph()[0].graph
        if scenario == "interrupt"
        else functional.workflow().my_workflow
    )
    if "version" not in signature(graph.stream).parameters:
        pytest.skip("requires upstream v2 support")
    execution = importlib.import_module("azure_functions_langgraph._execution_plan")
    original = execution.negotiate_version

    def reject_v2(
        method: Callable[..., Iterator[JsonValue]], version: str | None, name: str
    ) -> tuple[dict[str, str], str | None]:
        return (
            ({}, "regressed version admission")
            if version == "v2"
            else original(method, version, name)
        )

    monkeypatch.setattr(execution, "negotiate_version", reject_v2)
    diagnostic = importlib.import_module(f"parity_cases.{scenario}_stream")
    # Reload mirrors a fresh certifier process importing the regressed adapter.
    diagnostic = importlib.reload(diagnostic)
    # When the stream comparison runs, then adapter rejection cannot count as native incapability.
    result = module.stream_parity(module.handler_transport())
    assert result["outcome"] == "fail"
    assert (
        result["comparisons"]["v2:True:pause" if scenario == "interrupt" else "v2:scalar"] is False
    )
    assert result["versions"]["v2"] == {"upstream": "supported", "hosted": "failed"}
    assert result["versions"]["v1"] == {"upstream": "supported", "hosted": "executed"}


@pytest.mark.parametrize("reason", ["unrelated", "unsanitized"])
def test_interrupt_unrelated_rejection_cannot_certify_command_validation(
    approval: ModuleType, reason: str
) -> None:
    # Given real pause/resume execution with only the six malformed refusals replaced.
    call = approval.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if operation == "stream" and status == 422 and payload.get("version") == "v1":
            response = json.loads(body)
            if reason == "unrelated":
                response["detail"] = [{"loc": ["version"], "type": "literal_error"}]
            else:
                response["detail"][0]["input"] = "private-command"
            return status, json.dumps(response)
        return status, body

    # When diagnostics classify rejection evidence independently of valid resumes.
    result = approval.stream_parity(corrupt)

    # Then valid execution stays intact but none of the false refusals certifies validation.
    assert result["comparisons"]["v1:True:resume"] is True
    assert result["outcome"] == "fail"
    refusals = [value for key, value in result["comparisons"].items() if key.startswith("reject:")]
    assert refusals == [False] * 6


@pytest.mark.parametrize("answer", [False, 0])
def test_typed_handler_delivers_exact_resume_mapping(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, answer: bool | int
) -> None:
    # Given the unchanged official graph registered with an ordinary typed input schema.
    class Input(BaseModel):
        action_details: str
        status: str

    graph = approval.load_graph()[0].graph
    stream = graph.stream
    observed: list[JsonValue] = []

    @wraps(stream)
    def record(
        input: dict[str, JsonValue] | Command[str], **kwargs: JsonValue
    ) -> Iterator[JsonValue]:
        if isinstance(input, Command):
            observed.append(input.resume)
        yield from stream(input, **kwargs)

    monkeypatch.setattr(graph, "stream", record)
    app = LangGraphApp()
    app.register(graph, "typed", request_model=Input)
    handler = next(
        fn.get_user_function()
        for fn in app.function_app.get_functions()
        if fn.get_function_name() == "aflg_typed_stream"
    )
    config = {"configurable": {"thread_id": "typed-resume"}}
    handler(
        func.HttpRequest(
            method="POST",
            url="/stream",
            body=json.dumps({"input": approval.INITIAL, "config": config}).encode(),
        )
    )
    saved = graph.get_state(config).tasks[0].interrupts[0]
    expected = {saved.id: answer}
    # When the registered stream route resumes that checkpoint.
    response = handler(
        func.HttpRequest(
            method="POST",
            url="/stream",
            body=json.dumps({"command": {"resume": expected}, "config": config}).encode(),
        )
    )
    # Then the real graph receives the original ID and JSON type, not merely equal truthiness.
    assert response.status_code == 200
    assert json.dumps(observed, sort_keys=True) == json.dumps([expected], sort_keys=True)
