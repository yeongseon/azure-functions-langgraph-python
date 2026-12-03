from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Final

import pytest

ROOT: Final = Path(__file__).resolve().parents[1]


@pytest.fixture
def approval(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    module = importlib.import_module("parity_cases.interrupt_resume")
    return module


@pytest.fixture
def native_approval(approval: ModuleType) -> ModuleType:
    reason = approval.native_blocker()
    if reason is not None:
        pytest.skip(reason)
    return approval


@pytest.fixture
def hosted_approval(approval: ModuleType) -> ModuleType:
    reason = approval.dict_output_blocker()
    if reason is not None:
        pytest.skip(reason)
    return approval


@pytest.fixture
def comparable_approval(native_approval: ModuleType, hosted_approval: ModuleType) -> ModuleType:
    return native_approval


@pytest.mark.parametrize("index,status", [(0, "approved"), (1, "rejected")])
def test_native_command_resumes_original_graph(
    native_approval: ModuleType, index: int, status: str
) -> None:
    approval = native_approval
    # Given the unchanged official graph with its own in-memory checkpointer.
    # When the v3 driver is consumed before resuming on the same thread.
    observation = approval.native_observations()[index]
    # Then the interrupt, pending state and final decision remain observable.
    assert observation.output == {
        "initial": {
            "interrupts": [approval.QUESTION],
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


def test_native_http_resumes_explicit_commands(
    hosted_approval: ModuleType,
) -> None:
    approval = hosted_approval
    # Given a real registered handler, not a mock of graph execution.
    call = approval.handler_transport()
    # When initial execution is followed by an explicit resume command.
    observations = approval.hosted_observations(call)
    # Then both decisions finish while ordinary resume-shaped input remains accepted as state.
    for observation, status in zip(observations, ("approved", "rejected"), strict=True):
        assert observation.output["final"]["status"] == status
        assert observation.output["next"] == []
        assert observation.output["initial"]["interrupts"] == [approval.QUESTION]
        assert {"negative_http_statuses": [422, 422, 200]} in observation.events


def test_explicit_resume_matches_native_execution(comparable_approval: ModuleType) -> None:
    approval = comparable_approval
    # Given equivalent original graph/checkpointer implementations.
    # When native Command execution is compared with native HTTP transport.
    evidence = approval.run()
    # Then both valid decisions match actual output, pending/final state and node re-entry.
    assert evidence.outcome == "pass"
    assert all(evidence.comparisons.values())
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]
    assert evidence.backend == "InMemorySaver"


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

    def corrupt_initial(operation: str, payload: dict[str, object]) -> tuple[int, str]:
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
    evidence = approval.run(corrupt_initial)

    # Then corrupt initial evidence cannot certify parity.
    assert evidence.outcome == "fail"
    assert not all(evidence.comparisons.values())


def test_saved_final_state_mismatch_fails_parity(comparable_approval: ModuleType) -> None:
    approval = comparable_approval
    real_call = approval.handler_transport()

    def corrupt_state(operation: str, payload: dict[str, object]) -> tuple[int, str]:
        status, body = real_call(operation, payload)
        if operation == "state":
            decoded = json.loads(body)
            if decoded.get("values", {}).get("status") == "rejected":
                decoded["values"]["status"] = "approved"
                body = json.dumps(decoded)
        return status, body

    evidence = approval.run(corrupt_state)

    assert evidence.outcome == "fail"
    assert evidence.comparisons["1:output"] is False
    assert evidence.fingerprints["native"] != evidence.fingerprints["hosted"]


@pytest.mark.parametrize("replacement", ["", "different-interrupt-id"])
def test_corrupt_interrupt_identity_fails_parity(
    comparable_approval: ModuleType, replacement: str
) -> None:
    approval = comparable_approval
    real_call = approval.handler_transport()

    def corrupt_interrupt(operation: str, payload: dict[str, object]) -> tuple[int, str]:
        status, body = real_call(operation, payload)
        if operation == "invoke":
            decoded = json.loads(body)
            for item in decoded.get("output", {}).get("__interrupt__", []):
                item["id"] = replacement
            body = json.dumps(decoded)
        return status, body

    evidence = approval.run(corrupt_interrupt)

    assert evidence.outcome == "fail"
    assert evidence.comparisons["0:events"] is False
    assert evidence.comparisons["1:events"] is False


@pytest.mark.parametrize("failure", ["missing", "mismatch", "empty", "wrong-case", "host"])
def test_invalid_approval_evidence_is_rejected(
    approval: ModuleType, tmp_path: Path, failure: str
) -> None:
    report = importlib.import_module("parity_report")
    evidence = approval.run().model_dump(mode="json")
    if failure == "mismatch":
        evidence["comparisons"]["0:output"] = False
    path = tmp_path / "parity.json"
    if failure == "empty":
        evidence["comparisons"] = {}
        evidence["outcome"] = "pass"
    if failure == "wrong-case":
        evidence["case_id"] = "basic-stategraph"
    if failure == "host":
        evidence["level"] = "local-host"
    if failure != "missing":
        path.write_text(json.dumps(evidence))
    with pytest.raises((OSError, ValueError, RuntimeError)):
        report.require_evidence(path, "interrupt-resume", "registered-handler")


def test_summary_retains_failed_local_case(approval: ModuleType, tmp_path: Path) -> None:
    report = importlib.import_module("parity_report")
    directory = tmp_path / "official_langgraph_interrupt"
    directory.mkdir()
    evidence = approval.run()
    evidence.comparisons["0:output"] = False
    (directory / "parity.json").write_text(evidence.model_dump_json())
    assert report.manifest_report(tmp_path, (directory.name,), True) is False
    summary = json.loads((tmp_path / "parity-summary.json").read_text())
    row = next(case for case in summary["cases"] if case["id"] == "interrupt-resume")
    assert row["status"] == "blocked"
    assert row["evidence"] == []


def test_staged_host_keeps_original_graph(approval: ModuleType, tmp_path: Path) -> None:
    import ast

    approval.stage(tmp_path)
    original = approval.SOURCE.read_text().split(approval.DRIVER)[0]
    assert ast.dump(ast.parse((tmp_path / "interrupt_graph.py").read_text())) == ast.dump(
        ast.parse(original)
    )


def test_missing_capability_blocks_evidence_without_running_comparison(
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


def test_missing_dict_status_blocks_evidence(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval, "native_blocker", lambda: None)
    reason = "blocked: LangGraph resume-shaped dictionary output omits status"
    monkeypatch.setattr(approval, "dict_output_blocker", lambda: reason)
    evidence = approval.run()
    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason == reason
    assert evidence.comparisons == {"complete": False}


def test_probe_does_not_hide_unrelated_not_implemented(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    features = importlib.import_module("parity_cases.interrupt_features")
    graph = Mock()
    graph.stream_events.side_effect = NotImplementedError("unrelated callback failure")
    module = ModuleType("probe")
    setattr(module, "graph", graph)
    monkeypatch.setattr(features, "load_graph", lambda: (module, None))
    with pytest.raises(NotImplementedError, match="unrelated callback failure"):
        features.native_blocker()
