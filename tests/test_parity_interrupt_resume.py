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
    graph, _ = module.load_graph()
    if not hasattr(graph.graph, "stream_events"):
        pytest.skip("pinned upstream driver requires stream_events(version='v3')")
    return module


@pytest.mark.parametrize("index,status", [(0, "approved"), (1, "rejected")])
def test_native_command_resumes_original_graph(
    approval: ModuleType, index: int, status: str
) -> None:
    # Given the unchanged official graph with its own in-memory checkpointer.
    # When the v3 driver is consumed before resuming on the same thread.
    observation = approval.native_observations()[index]
    # Then the interrupt, pending state and final decision remain observable.
    assert observation.output == {
        "initial": {
            "interrupts": [approval.QUESTION],
            "values": approval.INITIAL,
            "next": ["approval"],
            "thread": "approval-true" if index == 0 else "approval-false",
        },
        "final": {**approval.INITIAL, "status": status},
        "next": [],
    }
    assert {"approval_entries": 1} in observation.events
    assert {"isolated": True} in observation.events
    assert {"history_has_pending": True} in observation.events
    assert {"invalid_truthy_status": "approved"} in observation.events


def test_native_http_does_not_decode_command_or_serialize_interrupt(
    approval: ModuleType,
) -> None:
    # Given a real registered handler, not a mock of graph execution.
    call = approval.handler_transport()
    # When initial execution is followed by a resume-shaped dictionary.
    observations = approval.hosted_observations(call)
    # Then native HTTP cannot finish the approval and loses structured interrupts.
    for observation in observations:
        assert observation.output["final"]["status"] == "pending"
        assert observation.output["next"] == ["approval"]
        assert isinstance(observation.output["initial"]["interrupts"][0], str)
        assert {"negative_http_statuses": [422, 422, 200]} in observation.events


def test_demonstrated_resume_mismatch_never_counts_as_pass(approval: ModuleType) -> None:
    # Given equivalent original graph/checkpointer implementations.
    # When native Command execution is compared with native HTTP transport.
    evidence = approval.run()
    # Then both valid decisions fail parity instead of silently substituting dict input.
    assert evidence.outcome == "fail"
    assert evidence.comparisons["0:output"] is False
    assert evidence.comparisons["1:output"] is False
    assert evidence.fingerprints["native"] != evidence.fingerprints["hosted"]
    assert evidence.backend == "InMemorySaver"


@pytest.mark.parametrize("failure", ["missing", "mismatch", "empty", "wrong-case", "host"])
def test_invalid_approval_evidence_is_rejected(
    approval: ModuleType, tmp_path: Path, failure: str
) -> None:
    report = importlib.import_module("parity_report")
    evidence = approval.run().model_dump(mode="json")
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
    (directory / "parity.json").write_text(approval.run().model_dump_json())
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
