from __future__ import annotations

from http.client import IncompleteRead
import importlib
from importlib.metadata import version
import json
from pathlib import Path
import shutil
from types import ModuleType
from typing import Any

from pydantic import JsonValue
import pytest

from tests.test_parity_interrupt_resume import approval as approval
from tests.test_parity_interrupt_resume import require_v3
from tests.test_parity_interrupt_resume import v3_events as v3_events


def with_host_inventory(evidence: Any) -> None:
    """Stand in for the Core Tools worker record the real host certification attaches."""
    env = evidence.environment
    env.update(
        worker_versions=json.dumps(
            {k: v for k, v in env.items() if k not in {"platform", "transport", "artifact_lane"}}
        ),
        core_tools="test",
        azurite="test",
        cleanup="test",
    )


@pytest.mark.parametrize(
    "failure",
    ["missing", "mismatch", "empty", "wrong-case", "host", "http-v3-claimed", "stream-failed"],
)
def test_invalid_approval_evidence_is_rejected(
    approval: ModuleType, tmp_path: Path, failure: str
) -> None:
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
    if failure == "http-v3-claimed":
        evidence["diagnostics"]["http_v3_events"] = {"status": "verified", "rejected": False}
    if failure == "stream-failed":
        evidence["diagnostics"]["streams"]["outcome"] = "fail"
    if failure == "missing":
        path.unlink()
    else:
        path.write_text(json.dumps(evidence))
    with pytest.raises((OSError, ValueError, RuntimeError)):
        report.require_evidence(path, "interrupt-resume", "registered-handler")


@pytest.mark.parametrize("blocker", ["v3", "unrelated"])
def test_requested_v3_blocker_fails_aggregate_but_not_invoke_contract(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, blocker: str
) -> None:
    # Given minimum-lane reports for both separately selectable interrupt contracts.
    reason = approval.V3_UNSUPPORTED if blocker == "v3" else "blocked: unrelated failure"
    monkeypatch.setattr(approval, "native_blocker", lambda: reason)
    report = importlib.import_module("parity_report")
    for name, produce in (
        ("official_langgraph_interrupt", approval.run),
        ("official_langgraph_interrupt_v3", approval.run_v3),
    ):
        directory = tmp_path / "store" / name
        directory.mkdir(parents=True)
        for filename, call in (
            ("parity.json", None),
            ("local-host.json", approval.handler_transport()),
        ):
            evidence = produce(call)
            evidence.environment.update({"langgraph": "1.0.0", "langgraph-prebuilt": "1.0.8"})
            if call is not None:
                with_host_inventory(evidence)
            (directory / filename).write_text(evidence.model_dump_json())

    def row(*selected: str, complete: bool) -> dict[str, Any]:
        output = tmp_path / f"output-{len(selected)}-{selected[0]}"
        for name in selected:
            shutil.copytree(tmp_path / "store" / name, output / name)
        assert report.manifest_report(output, selected, True, dependencies="minimum") is complete
        summary = json.loads((output / "parity-summary.json").read_text(encoding="utf-8"))
        cases: list[dict[str, Any]] = summary["cases"]
        return next(case for case in cases if case["id"] == "interrupt-resume")

    # When only the invoke contract is selected, then absent v3 does not fail it.
    selected = row("official_langgraph_interrupt", complete=True)
    assert selected["contracts"] == {
        "invoke_resume": "pass",
        "streams": "pass",
        "v3_events": "not requested; separate selection",
        "hosted_http_v3": "unsupported; no native HTTP v3 event contract",
    }
    # When v3 is also requested, then the blocker fails the aggregate without hiding invoke.
    both = row("official_langgraph_interrupt", "official_langgraph_interrupt_v3", complete=False)
    assert both["status"] == "blocked"
    assert both["reason"] == reason
    assert both["contracts"]["invoke_resume"] == "pass"
    assert both["contracts"]["v3_events"] == reason
    alone = row("official_langgraph_interrupt_v3", complete=False)
    assert alone["contracts"]["invoke_resume"] == "not selected"


def test_invoke_result_is_not_accepted_as_v3_evidence(approval: ModuleType, tmp_path: Path) -> None:
    # Given a passing invoke report relabeled as the upstream v3 event contract.
    evidence = approval.run().model_dump(mode="json")
    evidence["case_id"] = "interrupt-v3-events"
    path = tmp_path / "parity.json"
    path.write_text(json.dumps(evidence))
    # Then the report refuses to treat it as v3 evidence.
    with pytest.raises(RuntimeError, match="not upstream v3 event evidence"):
        importlib.import_module("parity_report").require_evidence(
            path, "interrupt-v3-events", "registered-handler"
        )


def test_real_minimum_probe_keeps_contracts_independent(approval: ModuleType) -> None:
    # Given the installed minimum graph, whichever v3 behavior it has.
    if version("langgraph") != "1.0.0":
        pytest.skip("requires installed minimum LangGraph")

    # When the unmodified probe and both producers execute the actual graph.
    baseline, v3 = approval.run(), approval.run_v3()

    # Then the invoke contract passes and v3 is blocked by an exact probe result.
    assert baseline.outcome == "pass"
    assert v3.outcome == "blocked"
    assert v3.blocked_reason in (
        approval.V3_UNSUPPORTED,
        "blocked: pinned approval driver requires graph.stream_events(version='v3')",
    )
    assert v3.comparisons == {"complete": False}


@pytest.mark.parametrize("counter", [1.0, True, "1"], ids=["float", "bool", "string"])
def test_report_rejects_counter_type_confusion(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, counter: float | bool | str
) -> None:
    # Given real native/hosted observations differing only in the hosted counter's type.
    hosted = approval.hosted_observations(approval.handler_transport())
    for observation in hosted:
        observation.events[2] = {"approval_entries": counter}
    monkeypatch.setattr(approval, "hosted_observations", lambda call: hosted)

    # When the report producer classifies the selected driver.
    evidence = approval.run()

    # Then unequal serialized evidence never passes, even if Python equality agrees.
    result = evidence.model_dump(mode="json")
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
def test_malformed_hosted_response_fails_invoke_contract(
    approval: ModuleType, operation: str, body: str
) -> None:
    real_call = approval.handler_transport()

    def corrupt_response(route: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        return (503, body) if route == operation else real_call(route, payload)

    evidence = approval.run(corrupt_response)

    assert evidence.outcome == "fail"
    assert evidence.comparisons == {"complete": False}


@pytest.mark.parametrize("version", ["1.0.0", "1.2.25"])
def test_unexpected_capability_gap_fails_instead_of_skipping(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setattr(approval, "native_blocker", lambda: "blocked: malformed v3 interrupt")
    monkeypatch.setattr("tests.test_parity_interrupt_resume.version", lambda name: version)

    with pytest.raises(pytest.fail.Exception):
        require_v3(approval)


def test_truncated_hosted_response_fails_invoke_contract(approval: ModuleType) -> None:
    real_call = approval.handler_transport()

    def truncated_state(route: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if route == "state":
            raise IncompleteRead(b"partial response", 20)
        status, body = real_call(route, payload)
        return status, body

    evidence = approval.run(truncated_state)

    assert evidence.outcome == "fail"
    assert evidence.comparisons == {"complete": False}
    assert evidence.diagnostics["error"] == "IncompleteRead"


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
def test_truncated_stream_response_fails_only_stream_contract(
    approval: ModuleType, phase: str, failure: str
) -> None:
    # Given an interrupted response after successful stream resume execution.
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

    # When the report producer encounters truncation, then the invoke result is retained.
    evidence = approval.run(truncate)
    assert evidence.outcome == "pass"
    assert evidence.diagnostics["streams"] == {
        "outcome": "fail",
        "comparisons": {"complete": False},
        "error": "IncompleteRead" if failure == "truncated" else "UnicodeDecodeError",
    }


def _strip(streams: dict[str, Any], mutation: str) -> None:
    comparisons = streams["comparisons"]
    if mutation == "empty-comparisons":
        streams["comparisons"] = {}
    elif mutation == "missing-key":
        del comparisons["v1:True:pause"]
    elif mutation == "false-value":
        comparisons["v1:True:resume"] = False
    elif mutation == "truthy-not-true":
        comparisons["v1:True:resume"] = 1
    elif mutation == "extra-key":
        comparisons["v3:True:pause"] = True
    elif mutation == "no-versions":
        del streams["versions"]
    elif mutation == "v1-unsupported":
        streams["versions"]["v1"] = {"upstream": "unsupported", "hosted": "rejection-confirmed"}
    elif mutation == "hosted-failed":
        streams["versions"]["v2"]["hosted"] = "failed"
    elif mutation == "no-checkpoint-keys":
        for key in [k for k in comparisons if k.endswith((":checkpoint", ":pending", ":final"))]:
            del comparisons[key]
    elif mutation == "checkpoint-not-inspected":
        streams["checkpoint_inspection"] = False
    elif mutation == "missing-unauthorized":
        del comparisons["unauthorized"]


@pytest.mark.parametrize(
    "mutation",
    [
        "empty-comparisons",
        "missing-key",
        "false-value",
        "truthy-not-true",
        "extra-key",
        "no-versions",
        "v1-unsupported",
        "hosted-failed",
        "no-checkpoint-keys",
        "checkpoint-not-inspected",
        "missing-unauthorized",
    ],
)
def test_hollow_stream_pass_cannot_certify_interrupt_evidence(
    approval: ModuleType, mutation: str
) -> None:
    # Given a valid baseline whose stream diagnostics claim outcome pass.
    policy = importlib.import_module("parity_policy")
    evidence = approval.run().model_dump(mode="json")
    policy.require_interrupt_contract(evidence)
    # When the per-version proof is hollowed out while the outcome stays pass.
    _strip(evidence["diagnostics"]["streams"], mutation)
    evidence["diagnostics"]["streams"]["outcome"] = "pass"
    # Then the aggregate refuses it.
    with pytest.raises(RuntimeError, match="per-version stream"):
        policy.require_interrupt_contract(evidence)
    evidence["diagnostics"]["streams"] = {"outcome": "pass"}
    with pytest.raises(RuntimeError, match="per-version stream"):
        policy.require_interrupt_contract(evidence)


@pytest.mark.parametrize("level", ["registered-handler", "local-host"])
def test_interrupt_evidence_must_match_artifact_lane(
    approval: ModuleType, tmp_path: Path, level: str
) -> None:
    # Given real interrupt evidence produced for the current lane.
    report = importlib.import_module("parity_report")
    evidence = approval.run(approval.handler_transport() if level == "local-host" else None)
    with_host_inventory(evidence)
    path = tmp_path / "e.json"
    path.write_text(evidence.model_dump_json())
    # When another lane is demanded, then provenance rejects it at both levels.
    lane = evidence.environment.get("artifact_lane")
    with pytest.raises(RuntimeError, match="artifact lane mismatch"):
        report.require_evidence(
            path,
            "interrupt-resume",
            level,
            artifact_lane="published" if lane != "published" else "candidate",
        )


@pytest.mark.parametrize("case", ["interrupt-resume", "functional-task"])
def test_local_host_evidence_requires_host_inventory(
    approval: ModuleType, tmp_path: Path, case: str
) -> None:
    # Given evidence claiming the local-host level but lacking host inventory.
    report = importlib.import_module("parity_report")
    module = (
        approval
        if case == "interrupt-resume"
        else importlib.import_module("parity_cases.functional_task")
    )
    evidence = module.run(module.handler_transport()).model_dump(mode="json")
    evidence["level"] = "local-host"
    for name in ("core_tools", "azurite", "cleanup"):
        evidence["environment"].pop(name, None)
    path = tmp_path / "e.json"
    path.write_text(json.dumps(evidence))
    # Then the host inventory check rejects it.
    with pytest.raises(RuntimeError):
        report.require_evidence(path, case, "local-host")


def _install_manifest_without_parent(monkeypatch: pytest.MonkeyPatch, report: ModuleType) -> None:
    real = report.importlib.util.spec_from_file_location

    class Loader:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def create_module(self, spec: Any) -> None:
            return None

        def exec_module(self, module: ModuleType) -> None:
            self.inner.exec_module(module)
            load = module.load_manifest

            def trimmed() -> Any:
                manifest = load()
                cases = [c for c in manifest.cases if c.id != "interrupt-resume"]
                return type("M", (), {"cases": cases})()

            setattr(module, "load_manifest", trimmed)

    def spec(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        found.loader = Loader(found.loader)
        return found

    monkeypatch.setattr(report.importlib.util, "spec_from_file_location", spec)


def test_v3_selection_requires_its_manifest_parent(
    approval: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given v3 evidence that is invalid, but the parent case removed from the manifest.
    report = importlib.import_module("parity_report")
    directory = tmp_path / "official_langgraph_interrupt_v3"
    directory.mkdir()
    (directory / "parity.json").write_text("{}")
    _install_manifest_without_parent(monkeypatch, report)
    # When only v3 is selected, then the aggregate is not complete.
    assert report.manifest_report(tmp_path, ("official_langgraph_interrupt_v3",), False) is False
    summary = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    assert "selected case missing from manifest" in summary["errors"]


def test_v3_pass_is_revoked_when_requested_host_evidence_fails(
    approval: ModuleType, tmp_path: Path
) -> None:
    # Given passing v3 handler evidence and a missing requested host file.
    if approval.native_blocker():
        pytest.skip(approval.native_blocker())
    report = importlib.import_module("parity_report")
    for name, produce in (
        ("official_langgraph_interrupt", approval.run),
        ("official_langgraph_interrupt_v3", approval.run_v3),
    ):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "parity.json").write_text(produce(None).model_dump_json())
        if name == "official_langgraph_interrupt":
            host = produce(approval.handler_transport())
            with_host_inventory(host)
            (directory / "local-host.json").write_text(host.model_dump_json())
    # When the aggregate requests local-host, then v3 reports failure, not pass.
    selected = ("official_langgraph_interrupt", "official_langgraph_interrupt_v3")
    assert report.manifest_report(tmp_path, selected, True) is False
    summary = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    row = next(c for c in summary["cases"] if c["id"] == "interrupt-resume")
    assert row["contracts"]["v3_events"].startswith("not verified")
    assert row["status"] == "blocked"
