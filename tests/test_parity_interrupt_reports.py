from __future__ import annotations

from http.client import IncompleteRead
import importlib
import json
from pathlib import Path
from types import ModuleType

from pydantic import JsonValue
import pytest

from tests.test_parity_interrupt_resume import approval as approval
from tests.test_parity_interrupt_resume import comparable_approval as comparable_approval
from tests.test_parity_interrupt_resume import legacy_invoke as legacy_invoke
from tests.test_parity_interrupt_resume import require_v3


@pytest.mark.parametrize("failure", ["missing", "mismatch", "empty", "wrong-case", "host"])
def test_invalid_approval_evidence_is_rejected(
    approval: ModuleType, tmp_path: Path, failure: str
) -> None:
    require_v3(approval)
    report = importlib.import_module("parity_report")
    evidence = approval.run().model_dump(mode="json")
    path = tmp_path / "parity.json"
    path.write_text(json.dumps(evidence))
    report.require_evidence(path, "interrupt-resume", "registered-handler")
    if failure == "mismatch":
        evidence["comparisons"]["0:output"] = False
    if failure == "empty":
        evidence["comparisons"] = {}
        evidence["outcome"] = "pass"
    if failure == "wrong-case":
        evidence["case_id"] = "basic-stategraph"
    if failure == "host":
        evidence["level"] = "local-host"
    if failure == "missing":
        path.unlink()
    else:
        path.write_text(json.dumps(evidence))
    with pytest.raises((OSError, ValueError, RuntimeError)):
        report.require_evidence(path, "interrupt-resume", "registered-handler")


@pytest.mark.parametrize("blocker", ["v3", "unrelated"])
def test_minimum_blocker_still_fails_aggregate(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, blocker: str
) -> None:
    # Given minimum-lane reports, including every requested host file.
    reason = approval.V3_UNSUPPORTED if blocker == "v3" else "blocked: unrelated failure"
    monkeypatch.setattr(approval, "native_blocker", lambda: reason)
    monkeypatch.setattr(approval, "version", lambda name: "1.0.0")
    report = importlib.import_module("parity_report")
    directory = tmp_path / "official_langgraph_interrupt"
    directory.mkdir()
    for filename, call in (
        ("parity.json", None),
        ("local-host.json", approval.handler_transport()),
    ):
        evidence = approval.run(call)
        evidence.environment.update({"langgraph": "1.0.0", "langgraph-prebuilt": "1.0.8"})
        (directory / filename).write_text(evidence.model_dump_json())
        if blocker == "v3":
            assert evidence.diagnostics["legacy_invoke"]["outcome"] == "pass"
        else:
            assert "legacy_invoke" not in evidence.diagnostics

    # When the aggregate considers otherwise complete transport artifacts.
    complete = report.manifest_report(tmp_path, (directory.name,), True, dependencies="minimum")

    # Then neither successful invoke diagnostics nor an unrelated blocker certify v3.
    assert complete is False
    summary = json.loads((tmp_path / "parity-summary.json").read_text())
    row = next(case for case in summary["cases"] if case["id"] == "interrupt-resume")
    assert row["status"] == "blocked"
    assert row["reason"] == reason
    assert row["evidence"] == []


def test_supported_lane_does_not_substitute_invoke(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval, "native_blocker", lambda: approval.V3_UNSUPPORTED)
    monkeypatch.setattr(approval, "version", lambda name: "1.2.25")

    evidence = approval.run()

    assert evidence.outcome == "blocked"
    assert "legacy_invoke" not in evidence.diagnostics


def test_real_minimum_probe_retains_diagnostic_boundary(approval: ModuleType) -> None:
    # Given the installed minimum graph, independent of the capability probe's result.
    if approval.version("langgraph") != "1.0.0":
        pytest.skip("requires installed minimum LangGraph")
    graph, _ = approval.load_graph()
    has_driver = callable(getattr(graph.graph, "stream_events", None))

    # When the unmodified probe and report producer execute the actual graph.
    evidence = approval.run()

    # Then inherited-but-unsupported v3 activates diagnostics; an absent method does not.
    assert evidence.outcome == "blocked"
    assert evidence.comparisons == {"complete": False}
    if has_driver:
        assert evidence.blocked_reason == approval.V3_UNSUPPORTED
        diagnostic = evidence.diagnostics["legacy_invoke"]
        assert diagnostic["outcome"] == "pass"
        assert diagnostic["fingerprints"]["native"] == diagnostic["fingerprints"]["hosted"]
    else:
        assert evidence.blocked_reason == (
            "blocked: pinned approval driver requires graph.stream_events(version='v3')"
        )
        assert "legacy_invoke" not in evidence.diagnostics


@pytest.mark.parametrize("counter", [1.0, True, "1"], ids=["float", "bool", "string"])
def test_report_rejects_counter_type_confusion(
    comparable_approval: ModuleType, monkeypatch: pytest.MonkeyPatch, counter: float | bool | str
) -> None:
    # Given real native/hosted observations differing only in the hosted counter's type.
    approval = comparable_approval
    hosted = approval.hosted_observations(approval.handler_transport())
    for observation in hosted:
        observation.events[2] = {"approval_entries": counter}
    monkeypatch.setattr(approval, "hosted_observations", lambda call: hosted)

    # When the report producer classifies the selected driver.
    evidence = approval.run()

    # Then unequal serialized evidence never passes, even if Python equality agrees.
    result = evidence.model_dump(mode="json")
    if "legacy_invoke" in evidence.diagnostics:
        assert evidence.outcome == "blocked"
        assert evidence.blocked_reason == approval.V3_UNSUPPORTED
        assert evidence.comparisons == {"complete": False}
        result = evidence.diagnostics["legacy_invoke"]
    assert result["fingerprints"]["native"] != result["fingerprints"]["hosted"]
    assert result["outcome"] == "fail"


@pytest.mark.parametrize(
    "message",
    ["unrelated callback failure", "stream_events(version='v3') is only supported: unrelated"],
)
def test_probe_does_not_hide_unrelated_not_implemented(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    from unittest.mock import Mock

    features = importlib.import_module("parity_cases.interrupt_features")
    graph = Mock()
    graph.stream_events.side_effect = NotImplementedError(message)
    module = ModuleType("probe")
    setattr(module, "graph", graph)
    monkeypatch.setattr(features, "load_graph", lambda: (module, None))

    with pytest.raises(NotImplementedError):
        features.native_blocker()


@pytest.mark.parametrize(
    "operation,body", [("state", "<html>unavailable</html>"), ("trace", "null")]
)
def test_malformed_legacy_response_preserves_v3_blocker(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, operation: str, body: str
) -> None:
    monkeypatch.setattr(approval, "native_blocker", lambda: approval.V3_UNSUPPORTED)
    monkeypatch.setattr(approval, "version", lambda name: "1.0.0")
    real_call = approval.handler_transport()

    def corrupt_response(route: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        return (503, body) if route == operation else real_call(route, payload)

    evidence = approval.run(corrupt_response)

    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason == approval.V3_UNSUPPORTED
    assert evidence.comparisons == {"complete": False}
    assert evidence.diagnostics["legacy_invoke"]["outcome"] == "fail"
    assert evidence.diagnostics["legacy_invoke"]["comparisons"] == {"complete": False}


@pytest.mark.parametrize("version", ["1.0.0", "1.2.25"])
def test_unexpected_capability_gap_fails_instead_of_skipping(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setattr(approval, "native_blocker", lambda: "blocked: malformed v3 interrupt")
    monkeypatch.setattr(approval, "version", lambda name: version)

    with pytest.raises(pytest.fail.Exception):
        require_v3(approval)


def test_truncated_legacy_http_response_preserves_v3_blocker(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(approval, "native_blocker", lambda: approval.V3_UNSUPPORTED)
    monkeypatch.setattr(approval, "version", lambda name: "1.0.0")
    real_call = approval.handler_transport()

    def truncated_state(route: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if route == "state":
            raise IncompleteRead(b"partial response", 20)
        status, body = real_call(route, payload)
        return status, body

    evidence = approval.run(truncated_state)

    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason == approval.V3_UNSUPPORTED
    assert evidence.comparisons == {"complete": False}
    diagnostic = evidence.diagnostics["legacy_invoke"]
    assert diagnostic["outcome"] == "fail"
    assert diagnostic["comparisons"] == {"complete": False}
    assert diagnostic["error"] == "IncompleteRead"


@pytest.mark.parametrize("field", ["values", "next"])
def test_stream_saved_state_corruption_fails_without_changing_sse(
    approval: ModuleType, field: str
) -> None:
    # Given real SSE with an independently corrupted saved snapshot.
    call = approval.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if operation == "state":
            snapshot = json.loads(body)
            snapshot[field] = {} if field == "values" else ["wrong-node"]
            return status, json.dumps(snapshot)
        return status, body

    # When stream evidence is produced, then SSE alone cannot certify saved state.
    result = approval.stream_parity(corrupt)
    assert result["outcome"] == "fail"
    assert result["comparisons"]["v1:True:pending"] is False
    assert result["comparisons"]["v1:True:final"] is False


def test_stream_id_normalization_does_not_rewrite_prompt_keys(approval: ModuleType) -> None:
    # Given an interrupt ID that coincides with an unchanged prompt key.
    call = approval.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if operation == "stream" and "input" in payload:
            # The literal "question" is a valid nonempty string ID, but normalizing
            # it must never rename the prompt's question key as collateral damage.
            frames = body.split("\n\n")
            for index, frame in enumerate(frames):
                if frame.startswith("event: data\ndata: "):
                    data = json.loads(frame.removeprefix("event: data\ndata: "))
                    record = data.get("data", data)
                    for item in record.get("__interrupt__", []):
                        item["id"] = "question"
                    frames[index] = "event: data\ndata: " + json.dumps(data)
            body = "\n\n".join(frames)
        return status, body

    # When checkpoint inspection is unavailable, only the ID field is normalized.
    result = approval.stream_parity(corrupt, inspect_checkpoint=False)
    # Then otherwise identical payloads still compare; this mode does not attest IDs.
    assert result["comparisons"]["v1:True:pause"] is True


@pytest.mark.parametrize("phase", ["resume", "trace"])
@pytest.mark.parametrize("failure", ["truncated", "invalid-utf8"])
def test_truncated_stream_response_retains_minimum_v3_blocker(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, phase: str, failure: str
) -> None:
    # Given an interrupted response after successful stream resume execution.
    monkeypatch.setattr(approval, "native_blocker", lambda: approval.V3_UNSUPPORTED)
    monkeypatch.setattr(approval, "version", lambda name: "1.0.0")
    call = approval.handler_transport()
    resumed = False

    def truncate(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        nonlocal resumed
        status, body = call(operation, payload)
        if operation == "stream" and status == 200 and "command" in payload:
            resumed = True
            if phase == "resume":
                if failure == "invalid-utf8":
                    b"private-response\xff".decode()
                raise IncompleteRead(b"partial", 20)
        if operation == "trace" and resumed and phase == "trace":
            if failure == "invalid-utf8":
                b"private-response\xff".decode()
            raise IncompleteRead(b"partial", 20)
        return status, body

    # When the report producer encounters truncation, then the v3 blocker is retained.
    evidence = approval.run(truncate)
    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason == approval.V3_UNSUPPORTED
    assert evidence.diagnostics["streams"] == {
        "outcome": "fail",
        "comparisons": {"complete": False},
        "error": "IncompleteRead" if failure == "truncated" else "UnicodeDecodeError",
    }
