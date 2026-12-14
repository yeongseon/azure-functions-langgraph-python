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
    sys.path.insert(0, str(ROOT / "scripts"))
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
    if example == "official_langgraph_basic":
        assert evidence.diagnostics["runtime_context"]["matched"] is True


@pytest.mark.parametrize(
    "failure",
    ["missing_end", "late_error", "missing_data", "unterminated", "leading_space", "raw_newline"],
)
def test_context_diagnostic_rejects_incomplete_stream(
    parity: Any, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    import azure.functions as func

    from azure_functions_langgraph import LangGraphApp

    probe = importlib.import_module("parity_cases.runtime_context")
    original = LangGraphApp._handle_stream

    def broken(self: Any, request: Any, registration: Any) -> func.HttpResponse:
        response = original(self, request, registration)
        body = response.get_body()
        if failure in {"missing_end", "late_error"}:
            body = body.replace(b"event: end\ndata: {}\n\n", b"")
        if failure == "late_error":
            body += b'event: error\ndata: {"error":"failed"}\n\nevent: end\ndata: {}\n\n'
        if failure == "missing_data":
            body = body.replace(b"event: data\ndata: ", b"event: data\n")
        if failure == "unterminated":
            body = body.rstrip(b"\n")
        if failure == "leading_space":
            body = b" " + body
        if failure == "raw_newline":
            body = body.replace(b'"value": ', b'"value":\n')
        return func.HttpResponse(body=body, mimetype="text/event-stream")

    monkeypatch.setattr(LangGraphApp, "_handle_stream", broken)
    with pytest.raises(RuntimeError, match="stream did not complete"):
        probe.run()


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
    report = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    assert complete is False
    assert len(report["cases"]) == 7
    assert all(
        row["status"] not in {"local-host verified", "Azure verified"} for row in report["cases"]
    )


@pytest.mark.parametrize("graph_version", ["1.0.0", "1.2.25"])
def test_summary_labels_fake_lane_and_leaves_other_cases_unverified(
    parity: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, graph_version: str
) -> None:
    _require_calculator(parity)
    environment = parity.environment()
    environment.update({"langgraph": graph_version, "langgraph-prebuilt": "1.0.8"})
    monkeypatch.setattr(parity, "environment", lambda: environment)
    directory = tmp_path / "official_langgraph_calculator"
    directory.mkdir()
    evidence = parity.run(directory.name)
    (directory / "parity.json").write_text(evidence.model_dump_json())
    lane = "minimum" if evidence.environment["langgraph"] == "1.0.0" else "current"
    assert manifest_report(tmp_path, (directory.name,), False, dependencies=lane)
    report = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    statuses = {row["id"]: row["status"] for row in report["cases"]}
    assert statuses["calculator-tools"] == "substituted-partial"
    assert statuses["basic-stategraph"] == "unverified"
    assert statuses["conversation-postgres"] == "blocked"


@pytest.mark.parametrize("corrupted", [False, True])
def test_certification_distinguishes_changed_state_through_registered_handlers(
    parity: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corrupted: bool
) -> None:
    transport = parity.handler_transport("official_langgraph_basic")

    def corrupt(operation: str, payload: dict[str, Any]) -> tuple[int, str]:
        status, body = transport(operation, payload)
        if operation == "invoke" and status == 200:
            parsed = json.loads(body)
            parsed["output"]["extra_field"] = 11
            body = json.dumps(parsed)
        return status, body

    runner = importlib.import_module("certify_primary_examples")
    monkeypatch.setattr(runner, "_certify_negative_fixture", lambda *args: None)
    monkeypatch.setattr(runner, "_install", lambda *args: None)

    def run(command: list[str], **kwargs: Any) -> str:
        if "--evidence" in command:
            evidence = parity.run(
                "official_langgraph_basic", corrupt if corrupted else None
            ).model_copy(update={"level": "registered-handler"})
            Path(command[command.index("--evidence") + 1]).write_text(evidence.model_dump_json())
        if any("certification_inventory.py" in argument for argument in command):
            return '{"version": "test-wheel"}'
        return ""

    monkeypatch.setattr(runner, "_run", run)
    wheel = tmp_path / "candidate.whl"
    wheel.write_bytes(b"candidate-wheel")
    config = runner.parse_args(
        [
            "candidate",
            "--wheel",
            str(wheel),
            "--parity",
            "--dependencies",
            "minimum" if parity.environment()["langgraph"] == "1.0.0" else "current",
            "--examples",
            "official_langgraph_basic",
            "--output-dir",
            str(tmp_path),
        ]
    )
    if corrupted:
        with pytest.raises(RuntimeError, match="parity evidence incomplete"):
            runner.certify(config)
    else:
        runner.certify(config)
    summary = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    assert summary["selected_evidence_complete"] is (not corrupted)
    assert summary["cases"][0]["status"] == ("blocked" if corrupted else "baseline-only")
    assert (tmp_path / "official_langgraph_basic/installed-versions.txt").exists()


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
    original = (ROOT / "examples/official_langgraph_basic/upstream_graph.py").read_text(
        encoding="utf-8"
    )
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
    report = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    assert report["selected_evidence_complete"] is False
    assert report["cases"][0]["status"] == "blocked"


@pytest.mark.parametrize("graph_version", ["1.0.0", "1.2.25"])
def test_incompatible_calculator_import_is_blocked_not_verified(
    parity: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, graph_version: str
) -> None:
    # Given the exact upstream import failure, before any graph is executed.
    def incompatible(name: str) -> ModuleType:
        raise ImportError(
            "cannot import name 'ExecutionInfo' from 'langgraph.runtime'",
            name="langgraph.runtime",
        )

    environment = parity.environment()
    environment.update({"langgraph": graph_version, "langgraph-prebuilt": "1.0.8"})
    monkeypatch.setattr(parity, "environment", lambda: environment)
    monkeypatch.setattr(parity.importlib, "import_module", incompatible)
    directory = tmp_path / "official_langgraph_calculator"
    directory.mkdir()
    # When the runner observes that incompatibility and aggregates its report.
    evidence = parity.run(directory.name)
    (directory / "parity.json").write_text(evidence.model_dump_json())
    lane = "minimum" if evidence.environment["langgraph"] == "1.0.0" else "current"
    complete = manifest_report(tmp_path, (directory.name,), False, dependencies=lane)
    report = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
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


@pytest.mark.parametrize(
    "failure",
    [
        "missing",
        "blocker",
        "skip",
        "unknown-case",
        "extra-case",
        "duplicate",
        "empty",
        "fixture-digest",
        "recorded-digest",
    ],
)
def test_selected_roster_rejects_incomplete_or_drifted_evidence(
    parity: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    example = "official_langgraph_basic"
    directory = tmp_path / example
    directory.mkdir()
    data = parity.run(example).model_dump(mode="json")
    examples: tuple[str, ...] = (example,)
    if failure == "blocker":
        data.update(outcome="blocked", blocked_reason="unapproved blocker")
    elif failure == "skip":
        data["outcome"] = "skipped"
    elif failure == "unknown-case":
        examples = ("unknown",)
    elif failure == "duplicate":
        examples = (example, example)
    elif failure == "empty":
        examples = ()
    elif failure == "extra-case":
        extra = tmp_path / "unknown"
        extra.mkdir()
        (extra / "parity.json").write_text(json.dumps(data))
    elif failure == "recorded-digest":
        data["source_sha256"] = "0" * 64
    elif failure == "fixture-digest":
        fixtures = tmp_path / "fixtures"
        fixtures.mkdir()
        (fixtures / "basic.py").write_text("changed upstream source")
        monkeypatch.setattr(importlib.import_module("parity_policy"), "BASELINES", fixtures)
    if failure != "missing":
        (directory / "parity.json").write_text(json.dumps(data))

    assert manifest_report(tmp_path, examples, False) is False
    summary = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    assert summary["selected_evidence_complete"] is False


@pytest.mark.parametrize(
    "mutation",
    [None, "reason", "probe", "version", "lane", "comparisons", "inputs", "fingerprints", "http"],
)
def test_only_exact_minimum_streaming_probe_can_be_a_non_gating_blocker(
    parity: Any, tmp_path: Path, mutation: str | None
) -> None:
    example = "official_langgraph_streaming"
    directory = tmp_path / example
    directory.mkdir()
    data = parity.run("official_langgraph_basic").model_dump(mode="json")
    data.update(
        case_id="streaming-updates",
        outcome="blocked",
        blocked_reason=(
            "blocked: installed LangGraph lacks stream version=v2 envelopes (type/ns/data)"
        ),
        source_sha256="8e268abd9694744e2b54f851adc8736bc6c33c35896bb2456397ce57b88c82df",
        comparisons={"complete": False},
        fingerprints={"native": parity.fingerprint([]), "hosted": parity.fingerprint([])},
        inputs=[
            {"input": value, "stream_mode": "updates", "version": "v2", "config": {}}
            for value in ({"topic": "ice cream"}, {"topic": 7})
        ],
        diagnostics={
            "http_v2_rejection": {"buffered": True, "true": True},
            "stream_v2_probe": [
                {"refine_topic": {"topic": "ice cream and cats"}},
                {"generate_joke": {"joke": "This is a joke about ice cream and cats"}},
            ],
        },
    )
    data["environment"]["langgraph"] = "1.0.0"
    data["environment"]["langgraph-prebuilt"] = "1.0.8"
    data["environment"]["artifact_lane"] = "candidate"
    if mutation == "reason":
        data["blocked_reason"] = "new blocker"
    elif mutation == "probe":
        data["diagnostics"] = {}
    elif mutation == "version":
        data["environment"]["langgraph"] = "1.2.25"
    elif mutation == "comparisons":
        data["comparisons"] = {}
    elif mutation == "inputs":
        data["inputs"][0]["version"] = "v1"
    elif mutation == "fingerprints":
        data["fingerprints"] = {"native": "legacy-trace", "hosted": "legacy-trace"}
    elif mutation == "http":
        data["diagnostics"].pop("http_v2_rejection")
    (directory / "parity.json").write_text(json.dumps(data))

    complete = manifest_report(
        tmp_path, (example,), False, dependencies="current" if mutation == "lane" else "minimum"
    )

    assert complete is (mutation is None)
    summary = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    row = next(case for case in summary["cases"] if case["id"] == "streaming-updates")
    assert row["status"] == "blocked"
    assert bool(row["evidence"]) is (mutation is None)


def test_selected_case_removed_from_manifest_and_evidence_fails(
    parity: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Path.read_text

    def without_selected(path: Path, *args: Any, **kwargs: Any) -> str:
        text = original(path, *args, **kwargs)
        if path.name == "official_langgraph_cases.json":
            manifest = json.loads(text)
            manifest["cases"] = [
                case for case in manifest["cases"] if case["id"] != "basic-stategraph"
            ]
            return json.dumps(manifest)
        return text

    monkeypatch.setattr(Path, "read_text", without_selected)

    assert manifest_report(tmp_path, ("official_langgraph_basic",), False) is False


def test_unselected_resume_is_unverified(tmp_path: Path) -> None:
    manifest_report(tmp_path, ("official_langgraph_basic",), False)

    report = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    row = next(case for case in report["cases"] if case["id"] == "interrupt-resume")
    assert row["status"] == "unverified"
    assert row["evidence"] == []


def test_nested_duplicate_evidence_fails(parity: Any, tmp_path: Path) -> None:
    example = "official_langgraph_basic"
    for parent in (tmp_path, tmp_path / "nested"):
        directory = parent / example
        directory.mkdir(parents=True)
        (directory / "parity.json").write_text(parity.run(example).model_dump_json())

    assert manifest_report(tmp_path, (example,), False) is False


@pytest.mark.parametrize(
    "lane,versions",
    [
        ("minimum", {"langgraph": "1.2.25", "langgraph-prebuilt": "1.0.8"}),
        ("minimum", {"langgraph": "1.0.0+vendor", "langgraph-prebuilt": "1.0.8"}),
        ("minimum", {"langgraph": "1.0.0", "langgraph-prebuilt": "1.0.9"}),
        ("minimum", {"langgraph": "1.0.0", "langgraph-prebuilt": "1.0.9rc1"}),
        ("minimum", {"langgraph": "1.0.0", "langgraph-prebuilt": "1.0.8rc1"}),
        ("minimum", {"langgraph": "1.0.0"}),
        ("current", {"langgraph": "1.0.0", "langgraph-prebuilt": "1.0.8"}),
        ("current", {"langgraph": "2.0.0", "langgraph-prebuilt": "1.0.8"}),
        ("current", {"langgraph": "2.0.0rc1", "langgraph-prebuilt": "1.0.8"}),
        ("current", {"langgraph": "1.2.0rc1", "langgraph-prebuilt": "1.0.8"}),
        ("current", {"langgraph": "not-a-version", "langgraph-prebuilt": "1.0.8"}),
    ],
)
def test_every_result_must_match_resolved_dependency_lane(
    parity: Any, tmp_path: Path, lane: str, versions: dict[str, str]
) -> None:
    example = "official_langgraph_basic"
    directory = tmp_path / example
    directory.mkdir()
    data = parity.run(example).model_dump(mode="json")
    data["environment"] = versions
    (directory / "parity.json").write_text(json.dumps(data))

    assert manifest_report(tmp_path, (example,), False, dependencies=lane) is False
