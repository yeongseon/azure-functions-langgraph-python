from __future__ import annotations

from collections.abc import Callable
import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Final

from pydantic import BaseModel, ConfigDict, JsonValue
import pytest

ROOT: Final = Path(__file__).resolve().parents[1]
QUESTION: Final = {"question": "Approve this action?", "details": "Transfer $500"}


@pytest.fixture
def approval(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    module = importlib.import_module("parity_cases.interrupt_resume")
    return module


@pytest.fixture(params=[False, True], ids=["v3", "legacy-invoke"])
def legacy_invoke(request: pytest.FixtureRequest, approval: ModuleType) -> bool:
    legacy = bool(request.param)
    if not legacy:
        require_v3(approval)
    return legacy


def require_v3(approval: ModuleType) -> None:
    reason = approval.native_blocker()
    if reason:
        if approval.version("langgraph") == "1.0.0" and reason in (
            approval.V3_UNSUPPORTED,
            "blocked: pinned approval driver requires graph.stream_events(version='v3')",
        ):
            pytest.skip(reason)
        pytest.fail(reason)


@pytest.fixture
def comparable_approval(
    approval: ModuleType, legacy_invoke: bool, monkeypatch: pytest.MonkeyPatch
) -> ModuleType:
    if legacy_invoke:
        monkeypatch.setattr(approval, "native_blocker", lambda: approval.V3_UNSUPPORTED)
        monkeypatch.setattr(approval, "version", lambda name: "1.0.0")
    return approval


class Comparison(BaseModel):
    model_config = ConfigDict(frozen=True)
    outcome: str
    comparisons: dict[str, bool]
    fingerprints: dict[str, str]


def comparison(
    approval: ModuleType,
    call: Callable[[str, dict[str, JsonValue]], tuple[int, str]] | None = None,
) -> Comparison:
    evidence = approval.run(call).model_dump(mode="json")
    if "legacy_invoke" in evidence["diagnostics"]:
        assert evidence["outcome"] == "blocked"
        assert evidence["blocked_reason"] == approval.V3_UNSUPPORTED
        assert evidence["comparisons"] == {"complete": False}
        return Comparison.model_validate(evidence["diagnostics"]["legacy_invoke"])
    return Comparison.model_validate(evidence)


@pytest.mark.parametrize(
    "true_streaming,async_mode", [(False, False), (False, True), (True, False), (True, True)]
)
def test_interrupt_stream_matches_direct_upstream(
    approval: ModuleType, true_streaming: bool, async_mode: bool
) -> None:
    if true_streaming:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    functional = importlib.import_module("parity_cases.functional_task")
    call = functional.stream_transport(
        approval.load_graph()[0].graph,
        native_json=False,
        true_streaming=true_streaming,
        async_mode=async_mode,
    )
    assert approval.stream_parity(call, inspect_checkpoint=False)["outcome"] == "pass"


@pytest.mark.parametrize("corruption", ["prompt", "identity", "terminal", "decision"])
def test_interrupt_stream_corruption_fails_comparison(
    approval: ModuleType, corruption: str
) -> None:
    call = approval.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if operation == "stream":
            old, new = {
                "prompt": ("Transfer $500", "Transfer $900"),
                "identity": ('"id": "', '"id": "wrong-'),
                "terminal": ("event: end", "event: data"),
                "decision": ('"approved"', '"rejected"'),
            }[corruption]
            body = body.replace(old, new)
        return status, body

    assert approval.stream_parity(corrupt)["outcome"] == "fail"


@pytest.mark.parametrize("index,status", [(0, "approved"), (1, "rejected")])
def test_native_command_resumes_original_graph(
    approval: ModuleType, legacy_invoke: bool, index: int, status: str
) -> None:
    # Given the unchanged official graph with its own in-memory checkpointer.
    # When the selected native driver pauses and resumes on the same thread.
    observation = approval.native_observations(legacy_invoke=legacy_invoke)[index]
    # Then the interrupt, pending state and final decision remain observable.
    assert observation.output == {
        "initial": {
            "interrupts": [QUESTION],
            "invoke_values": approval.INITIAL,
            "values": approval.INITIAL,
            "next": ["approval"],
            "thread": "approval-true" if index == 0 else "approval-false",
        },
        "final": {**approval.INITIAL, "status": status},
        "saved_final": {**approval.INITIAL, "status": status},
        "next": [],
    }
    assert {"approval_entries": 1} in observation.events
    assert {"isolated": True} in observation.events
    assert {"pending_after_resume": False} in observation.events
    assert {"interrupt_identity_preserved": True} in observation.events


def test_native_http_resumes_explicit_commands(
    approval: ModuleType,
) -> None:
    # Given a real registered handler, not a mock of graph execution.
    call = approval.handler_transport()
    # When initial execution is followed by an explicit resume command.
    observations = approval.hosted_observations(call)
    # Then both decisions finish while ordinary resume-shaped input remains accepted as state.
    for observation, status in zip(observations, ("approved", "rejected"), strict=True):
        assert observation.output["final"]["status"] == status
        assert observation.output["next"] == []
        assert observation.output["initial"]["interrupts"] == [QUESTION]
        assert {"negative_http_statuses": [422, 422, 200]} in observation.events


def test_explicit_resume_matches_native_execution(comparable_approval: ModuleType) -> None:
    approval = comparable_approval
    # Given equivalent original graph/checkpointer implementations.
    # When native Command execution is compared with native HTTP transport.
    evidence = comparison(approval)
    # Then both valid decisions match actual output, pending/final state and node re-entry.
    assert evidence.outcome == "pass"
    assert all(evidence.comparisons.values())
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]


@pytest.mark.parametrize(
    "corruption",
    [
        "http-status",
        "malformed-entry",
        "null",
        "missing-value",
        "null-output",
        "html-error",
        "missing-state",
        "corrupt-state",
    ],
)
def test_initial_response_corruption_fails_parity(
    comparable_approval: ModuleType, corruption: str
) -> None:
    # Given the real transport with only the initial response corrupted.
    approval = comparable_approval
    real_call = approval.handler_transport()

    def corrupt_initial(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = real_call(operation, payload)
        if operation == "invoke" and payload.get("input") == approval.INITIAL:
            if corruption == "html-error":
                return 503, "<html>Service unavailable</html>"
            if corruption == "http-status":
                return 503, body
            decoded = json.loads(body)
            if corruption == "null-output":
                decoded["output"] = None
            elif corruption == "null":
                decoded["output"]["__interrupt__"] = None
            elif corruption == "missing-value":
                del decoded["output"]["__interrupt__"][0]["value"]
            elif corruption == "missing-state":
                del decoded["output"]["status"]
            elif corruption == "corrupt-state":
                decoded["output"]["status"] = "approved"
            else:
                decoded["output"]["__interrupt__"].append("malformed-interrupt")
            return status, json.dumps(decoded)
        return status, body

    # When all later resume/state calls still succeed.
    evidence = comparison(approval, corrupt_initial)

    # Then corrupt initial evidence cannot certify parity.
    assert evidence.outcome == "fail"
    assert not all(evidence.comparisons.values())


def test_saved_final_state_mismatch_fails_parity(comparable_approval: ModuleType) -> None:
    approval = comparable_approval
    real_call = approval.handler_transport()

    def corrupt_state(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = real_call(operation, payload)
        if operation == "state":
            decoded = json.loads(body)
            if decoded.get("values", {}).get("status") == "rejected":
                decoded["values"]["status"] = "approved"
                body = json.dumps(decoded)
        return status, body

    evidence = comparison(approval, corrupt_state)

    assert evidence.outcome == "fail"
    assert evidence.comparisons["1:output"] is False
    assert evidence.fingerprints["native"] != evidence.fingerprints["hosted"]


@pytest.mark.parametrize("replacement", ["", "different-interrupt-id"])
def test_corrupt_interrupt_identity_fails_parity(
    comparable_approval: ModuleType, replacement: str
) -> None:
    approval = comparable_approval
    real_call = approval.handler_transport()

    def corrupt_interrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = real_call(operation, payload)
        if operation == "invoke":
            decoded = json.loads(body)
            for item in decoded.get("output", {}).get("__interrupt__", []):
                item["id"] = replacement
            body = json.dumps(decoded)
        return status, body

    evidence = comparison(approval, corrupt_interrupt)

    assert evidence.outcome == "fail"
    assert evidence.comparisons["0:events"] is False
    assert evidence.comparisons["1:events"] is False


def test_staged_host_keeps_original_graph(approval: ModuleType, tmp_path: Path) -> None:
    import ast

    approval.stage(tmp_path)
    graph = importlib.import_module("parity_cases.interrupt_graph")
    original = graph.SOURCE.read_text().split(graph.DRIVER)[0]
    assert ast.dump(ast.parse((tmp_path / "interrupt_graph.py").read_text())) == ast.dump(
        ast.parse(original)
    )


def test_missing_capability_blocks_requested_v3_evidence(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reason = "blocked: compiled approval graph does not implement stream_events(version='v3')"
    monkeypatch.setattr(approval, "native_blocker", lambda: reason)
    evidence = approval.run()
    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason == reason
    assert evidence.comparisons == {"complete": False}
    assert evidence.checks == {}
    path = tmp_path / "blocked.json"
    path.write_text(evidence.model_dump_json())
    report = importlib.import_module("parity_report")
    with pytest.raises(report.BlockedEvidenceError, match="compiled approval graph"):
        report.require_evidence(path, "interrupt-resume", "registered-handler")


def test_unrelated_blocker_does_not_run_legacy_comparison(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    reason = "blocked: pinned v3 approval driver does not expose structured interrupt values"
    monkeypatch.setattr(approval, "native_blocker", lambda: reason)
    monkeypatch.setattr(approval, "version", lambda name: "1.0.0")
    evidence = approval.run()
    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason == reason
    assert evidence.comparisons == {"complete": False}
    assert "legacy_invoke" not in evidence.diagnostics
    assert evidence.diagnostics["streams"]["outcome"] == "pass"


@pytest.mark.parametrize("operation", ["state", "trace"])
def test_failed_http_status_fails_comparison(
    comparable_approval: ModuleType, operation: str
) -> None:
    real_call = comparable_approval.handler_transport()

    def corrupt_status(route: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = real_call(route, payload)
        return (503 if route == operation else status), body

    evidence = comparison(comparable_approval, corrupt_status)

    assert evidence.outcome == "fail"
    assert evidence.comparisons["0:error"] is False
    assert evidence.comparisons["1:error"] is False


def test_original_driver_executes_v3_for_initial_and_resume(approval: ModuleType) -> None:
    from unittest.mock import patch

    require_v3(approval)
    native = importlib.import_module("parity_cases.interrupt_native")
    graph_type = type(native.load_graph()[0].graph)
    with patch.object(
        graph_type, "stream_events", autospec=True, side_effect=graph_type.stream_events
    ) as driver:
        evidence = approval.run()

    assert evidence.outcome == "pass"
    assert len(driver.call_args_list) == 5
    scenario_calls = driver.call_args_list[1:]
    for initial, resume in (scenario_calls[:2], scenario_calls[2:]):
        assert initial.args[1] == approval.INITIAL
        assert initial.kwargs["version"] == resume.kwargs["version"] == "v3"
        assert initial.kwargs["config"] == resume.kwargs["config"]
    assert [call.args[1].resume for call in scenario_calls[1::2]] == [True, False]
