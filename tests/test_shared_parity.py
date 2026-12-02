from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import TYPE_CHECKING, Any

import pytest

ROOT = Path(__file__).resolve().parents[1]

if TYPE_CHECKING:
    from scripts.parity_report import Observation, compare, manifest_report, require_evidence
else:
    _SPEC = importlib.util.spec_from_file_location(
        "parity_report", ROOT / "scripts/parity_report.py"
    )
    assert _SPEC is not None and _SPEC.loader is not None
    _REPORT = importlib.util.module_from_spec(_SPEC)
    sys.modules[_SPEC.name] = _REPORT
    _SPEC.loader.exec_module(_REPORT)
    Observation = _REPORT.Observation
    compare = _REPORT.compare
    manifest_report = _REPORT.manifest_report
    require_evidence = _REPORT.require_evidence


@pytest.fixture
def parity(monkeypatch: pytest.MonkeyPatch) -> Any:
    pytest.importorskip("langchain")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    return importlib.import_module("certify_parity")


def _require_calculator(parity: ModuleType) -> None:
    reason = parity.calculator_import_blocker()
    if reason is not None:
        pytest.skip(reason)


@pytest.mark.parametrize("example", ["official_langgraph_basic", "official_langgraph_calculator"])
def test_native_and_registered_handler_share_success_error_and_stream_contracts(
    parity: Any, example: str
) -> None:
    if example == "official_langgraph_calculator":
        _require_calculator(parity)
    evidence = parity.run(example)
    assert evidence.outcome == "pass"
    assert len(evidence.comparisons) == 6
    assert all(evidence.comparisons.values())


def test_calculator_actually_executes_tool_loop(parity: Any) -> None:
    _require_calculator(parity)
    observation = parity.native_observations("official_langgraph_calculator")[0]
    assert observation.output["llm_calls"] == 2
    messages = observation.output["messages"]
    assert messages[1]["tool_calls"] == [
        {"name": "add", "args": {"a": 3, "b": 4}, "id": "call-1", "type": "tool_call"}
    ]
    assert messages[2]["tool_call_id"] == messages[1]["tool_calls"][0]["id"]
    assert messages[2]["content"] == messages[3]["content"] == "7"
    assert len(observation.events) == 5


@pytest.mark.parametrize("field", ["output", "error", "events"])
def test_changed_observation_never_passes(field: str) -> None:
    native = Observation(output={"state": 7}, error=None, events=[{"event": "end"}])
    hosted = Observation.model_validate(
        {**native.model_dump(), field: ["wrong"] if field == "events" else "wrong"}
    )
    assert not all(compare([native], [hosted]).values())


@pytest.mark.parametrize(
    "native,hosted", [([], []), ([Observation(output=1, error=None, events=[1])], [])]
)
def test_missing_observations_never_pass(
    native: list[Observation], hosted: list[Observation]
) -> None:
    assert compare(native, hosted) == {"complete": False}


@pytest.mark.parametrize(
    "failure",
    ["missing", "empty", "failed", "skipped", "blocked", "comparisons", "case", "fingerprint"],
)
def test_missing_or_invalid_report_never_passes(parity: Any, tmp_path: Path, failure: str) -> None:
    report = tmp_path / "report.json"
    data = parity.run("official_langgraph_basic").model_dump(mode="json")
    if failure == "empty":
        data = {}
    elif failure in {"failed", "skipped", "blocked"}:
        data["outcome"] = "fail" if failure == "failed" else failure
    elif failure == "comparisons":
        data["comparisons"] = {}
    elif failure == "case":
        data["case_id"] = "calculator-tools"
    elif failure == "fingerprint":
        data["fingerprints"]["hosted"] = "wrong"
    if failure != "missing":
        report.write_text(json.dumps(data))
    with pytest.raises((OSError, ValueError, RuntimeError)):
        require_evidence(report, "basic-stategraph", "registered-handler")


def test_manifest_does_not_promote_history_or_missing_host_evidence(
    parity: Any, tmp_path: Path
) -> None:
    directory = tmp_path / "official_langgraph_basic"
    directory.mkdir()
    (directory / "parity.json").write_text(parity.run(directory.name).model_dump_json())
    complete = manifest_report(tmp_path, (directory.name,), True)
    report = json.loads((tmp_path / "parity-summary.json").read_text())
    assert complete is False
    assert len(report["cases"]) == 7
    assert all(
        row["status"] not in {"local-host verified", "Azure verified"} for row in report["cases"]
    )


def test_summary_labels_fake_lane_and_leaves_other_cases_unverified(
    parity: Any, tmp_path: Path
) -> None:
    _require_calculator(parity)
    directory = tmp_path / "official_langgraph_calculator"
    directory.mkdir()
    (directory / "parity.json").write_text(parity.run(directory.name).model_dump_json())
    assert manifest_report(tmp_path, (directory.name,), False)
    report = json.loads((tmp_path / "parity-summary.json").read_text())
    statuses = {row["id"]: row["status"] for row in report["cases"]}
    assert statuses["calculator-tools"] == "substituted-partial"
    assert statuses["basic-stategraph"] == "unverified"
    assert statuses["conversation-postgres"] == "blocked"


def test_changed_state_is_detected_through_real_transport(parity: Any) -> None:
    transport = parity.handler_transport("official_langgraph_basic")

    def corrupt(operation: str, payload: dict[str, Any]) -> tuple[int, str]:
        status, body = transport(operation, payload)
        if operation == "invoke" and status == 200:
            parsed = json.loads(body)
            parsed["output"]["extra_field"] = 11
            body = json.dumps(parsed)
        return status, body

    assert parity.run("official_langgraph_basic", corrupt).outcome == "fail"


def test_report_discards_payloads_and_environment_secrets(
    parity: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_calculator(parity)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-canary")
    report = parity.run("official_langgraph_calculator").model_dump_json()
    assert "secret-canary" not in report
    assert "tool_call_id" not in report.split('"source_diff"')[0]


def test_message_type_mismatch_survives_normalization(parity: Any) -> None:
    assert parity.normalize(
        {"type": "human", "data": {"type": "ai", "content": "7"}}
    ) != parity.normalize({"type": "ai", "data": {"type": "ai", "content": "7"}})


def test_graph_logic_change_is_rejected_before_execution(
    parity: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "examples/official_langgraph_basic"
    directory.mkdir(parents=True)
    original = (ROOT / "examples/official_langgraph_basic/upstream_graph.py").read_text()
    (directory / "upstream_graph.py").write_text(
        original.replace('"extra_field": 10', '"extra_field": 11')
    )
    monkeypatch.setattr(parity, "ROOT", tmp_path)
    with pytest.raises(RuntimeError, match="graph logic change"):
        parity.run(directory.name)


def test_failed_rerun_cannot_reuse_previous_evidence(
    parity: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = importlib.import_module("certify_primary_examples")
    example = "official_langgraph_basic"
    directory = tmp_path / example
    directory.mkdir()
    (directory / "parity.json").write_text(parity.run(example).model_dump_json())

    def fail(config: Any) -> None:
        raise RuntimeError("installation unavailable")

    monkeypatch.setattr(runner, "_certify_examples", fail)
    config = runner.CertificationConfig(
        lane="published",
        wheel=None,
        output_dir=tmp_path,
        python="3.11",
        uv="uv",
        examples=(example,),
        parity=True,
    )
    with pytest.raises(RuntimeError, match="installation unavailable"):
        runner.certify(config)
    report = json.loads((tmp_path / "parity-summary.json").read_text())
    assert report["selected_evidence_complete"] is False
    assert report["cases"][0]["status"] == "blocked"


def test_incompatible_calculator_import_is_blocked_not_verified(
    parity: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given the exact upstream import failure, before any graph is executed.
    def incompatible(name: str) -> ModuleType:
        raise ImportError(
            "cannot import name 'ExecutionInfo' from 'langgraph.runtime'",
            name="langgraph.runtime",
        )

    monkeypatch.setattr(parity.importlib, "import_module", incompatible)
    directory = tmp_path / "official_langgraph_calculator"
    directory.mkdir()
    # When the runner observes that incompatibility and aggregates its report.
    evidence = parity.run(directory.name)
    (directory / "parity.json").write_text(evidence.model_dump_json())
    complete = manifest_report(tmp_path, (directory.name,), False)
    report = json.loads((tmp_path / "parity-summary.json").read_text())
    # Then blocked evidence retains its reason and cannot count as a pass.
    assert evidence.outcome == "blocked"
    assert evidence.comparisons == {"complete": False}
    assert complete is False
    row = next(case for case in report["cases"] if case["id"] == "calculator-tools")
    assert row["status"] == "blocked"
    assert row["reason"] == evidence.blocked_reason
    assert row["evidence"] == []


@pytest.mark.parametrize(
    "module,symbol", [("langgraph.runtime", "OtherSymbol"), ("other", "ExecutionInfo")]
)
def test_calculator_probe_does_not_hide_unrelated_import_failures(
    parity: ModuleType, monkeypatch: pytest.MonkeyPatch, module: str, symbol: str
) -> None:
    # Given an import error other than the confirmed upstream incompatibility.
    def unrelated(name: str) -> ModuleType:
        raise ImportError(f"cannot import name '{symbol}' from '{module}'", name=module)

    monkeypatch.setattr(parity.importlib, "import_module", unrelated)
    # When probing calculator imports, then the unrelated failure still propagates.
    with pytest.raises(ImportError):
        parity.calculator_import_blocker()
