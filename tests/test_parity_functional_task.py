from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import TYPE_CHECKING

import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.protocols import InvocableGraph

if TYPE_CHECKING:
    from pydantic import JsonValue

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def functional(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    spec = importlib.util.spec_from_file_location(
        "parity_cases.functional_task", ROOT / "scripts/parity_cases/functional_task.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_native_task_state_and_checkpoint_replay(functional: ModuleType) -> None:
    result = functional.native_probe()
    assert result == {
        "output": 6,
        "task_results": [6],
        "state": 6,
        "replay": 6,
        "completed_resume": 6,
        "history": [{"values": 6, "next": []}, {"values": None, "next": ["my_workflow"]}],
        "isolated_state": {},
        "checkpointer_preserved": True,
    }


def test_host_transport_reads_the_invoked_thread(
    functional: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = importlib.import_module("certify_upstream_host")
    call = functional.handler_transport()

    def request_text(
        port: int, path: str, payload: dict[str, JsonValue] | None, key: str
    ) -> tuple[int, str]:
        if path.endswith("/state"):
            if path != "/api/graphs/official_functional/threads/workflow-1/state":
                return 200, '{"values": {}}'
            state_result: tuple[int, str] = call("state", {})
            return state_result
        invoke_result: tuple[int, str] = call(path.rsplit("/", 1)[-1], payload or {})
        return invoke_result

    monkeypatch.setattr(host, "request_text", request_text)
    evidence = functional.run(
        lambda operation, payload: host.parity_request(
            7775, "/api/graphs/official_functional", operation, payload, "key"
        )
    )
    assert evidence.outcome == "pass"


def test_scalar_and_null_continue_same_thread(functional: ModuleType) -> None:
    call = functional.handler_transport()
    for value in (3, None):
        status, body = call(
            "invoke", {"input": value, "config": {"configurable": {"thread_id": "workflow-1"}}}
        )
        assert status == 200
        assert json.loads(body) == {"output": 6}


def test_state_transport_preserves_scalar_after_hosted_invoke(functional: ModuleType) -> None:
    call = functional.handler_transport()
    call("invoke", functional.payloads()[0])
    status, body = call("state", {})
    assert status == 200
    assert json.loads(body)["values"] == 6


def test_registration_verifies_scalar_and_continuation(functional: ModuleType) -> None:
    evidence = functional.run()
    assert evidence.case_id == "functional-task"
    assert evidence.outcome == "pass"
    assert evidence.comparisons == {
        "invoke": True,
        "continuation": True,
        "state": True,
        "missing_input": True,
        "both_keys": True,
    }
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]
    assert evidence.diagnostics["streams"]["outcome"] == "pass"


def test_legacy_wheel_records_blocked_evidence_and_stages_host(
    functional: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    register = LangGraphApp.register

    def legacy_register(self: LangGraphApp, graph: InvocableGraph, name: str) -> None:
        register(self, graph, name)

    monkeypatch.setattr(LangGraphApp, "register", legacy_register)

    evidence = functional.run()
    functional.stage(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    staged = importlib.import_module("certify_upstream_examples").load_file(
        tmp_path / "function_app.py", "_functional_legacy_app"
    )

    assert evidence.outcome == "blocked"
    assert evidence.blocked_reason
    assert evidence.comparisons["invoke"] is False
    assert "aflg_official_functional_invoke" in {
        function.get_function_name() for function in staged.app.get_functions()
    }


@pytest.mark.parametrize("failure", ["missing", "malformed", "mismatch", "unexpected-success"])
def test_unexpected_transport_is_never_certified(functional: ModuleType, failure: str) -> None:
    def broken(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        match failure:
            case "missing":
                raise OSError("missing evidence")
            case "malformed":
                return 200, "not-json"
            case "mismatch":
                return 200, '{"output": 8, "values": 8}'
            case _:
                return 200, '{"output": 6, "values": 6}'

    if failure in {"missing", "malformed"}:
        with pytest.raises((OSError, ValueError)):
            functional.run(broken)
    else:
        assert functional.run(broken).outcome == "fail"


def test_failed_native_baseline_cannot_be_reported_as_blocked(
    functional: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(functional, "native_probe", lambda: {"output": 8})
    with pytest.raises(RuntimeError, match="native functional"):
        functional.run()


def test_modified_upstream_source_rejected(
    functional: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "functional_task.py").write_text("raise RuntimeError('changed')")
    monkeypatch.setattr(functional, "BASELINES", tmp_path)
    with pytest.raises(RuntimeError, match="fixture changed"):
        functional.workflow()


def test_staged_host_keeps_original_workflow(
    functional: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    functional.stage(tmp_path)
    assert (tmp_path / "functional_task.py").read_bytes() == (
        ROOT / "scripts/upstream_baselines/functional_task.py"
    ).read_bytes()
    monkeypatch.syspath_prepend(str(tmp_path))
    app = importlib.import_module("certify_upstream_examples").load_file(
        tmp_path / "function_app.py", "_functional_staged_app"
    )
    assert "aflg_official_functional_state" in {
        function.get_function_name() for function in app.app.get_functions()
    }


def test_shared_runner_routes_functional_and_accepts_complete_evidence(
    functional: ModuleType, tmp_path: Path
) -> None:
    runner = importlib.import_module("certify_parity")
    report = importlib.import_module("parity_report")
    example = "official_langgraph_functional"
    directory = tmp_path / example
    directory.mkdir()
    evidence = runner.run(example)
    assert runner.payloads(example)[0]["input"] == 3
    (directory / "parity.json").write_text(evidence.model_dump_json())
    lane = "minimum" if evidence.environment["langgraph"] == "1.0.0" else "current"
    assert report.manifest_report(tmp_path, (example,), False, dependencies=lane) is True
    summary = json.loads((tmp_path / "parity-summary.json").read_text())
    row = next(item for item in summary["cases"] if item["id"] == "functional-task")
    assert row["status"] == "baseline-only"
    assert len(row["evidence"]) == 1


def test_unselected_functional_case_is_unverified(functional: ModuleType, tmp_path: Path) -> None:
    report = importlib.import_module("parity_report")

    report.manifest_report(tmp_path, ("official_langgraph_basic",), False)

    summary = json.loads((tmp_path / "parity-summary.json").read_text())
    row = next(item for item in summary["cases"] if item["id"] == "functional-task")
    assert row["status"] == "unverified"
    assert row["evidence"] == []


def test_cli_accepts_functional_only_in_parity_lane(functional: ModuleType) -> None:
    runner = importlib.import_module("certify_primary_examples")
    args = ["published", "--examples", "official_langgraph_functional"]
    with pytest.raises(SystemExit):
        runner.parse_args(args)
    assert runner.parse_args([*args, "--parity"]).examples == ("official_langgraph_functional",)


def test_default_parity_retains_functional_but_requires_explicit_interrupt(
    functional: ModuleType,
) -> None:
    runner = importlib.import_module("certify_primary_examples")
    assert runner.parse_args(["published", "--parity"]).examples == (
        "official_langgraph_basic",
        "official_langgraph_calculator",
        "official_langgraph_functional",
    )


def test_forged_pass_cannot_promote_missing_task_evidence(
    functional: ModuleType, tmp_path: Path
) -> None:
    evidence = functional.run().model_dump(mode="json")
    evidence["outcome"] = "pass"
    evidence["comparisons"] = {"complete": True}
    path = tmp_path / "forged.json"
    path.write_text(json.dumps(evidence))
    with pytest.raises(RuntimeError, match="missing or failed parity evidence"):
        importlib.import_module("parity_report").require_evidence(
            path, "functional-task", "registered-handler"
        )


@pytest.mark.parametrize(
    "body", ["<html>invalid</html>", '{"detail":[]}', '{"detail":[{"loc":[],"type":"missing"}]}']
)
def test_unrelated_rejection_cannot_certify_envelope_parity(
    functional: ModuleType, body: str
) -> None:
    call = functional.handler_transport()

    def corrupt_error(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, original = call(operation, payload)
        return (422, body) if status == 422 else (status, original)

    evidence = functional.run(corrupt_error)

    assert evidence.outcome == "fail"


def test_ignored_input_cannot_certify_command_exclusivity(functional: ModuleType) -> None:
    call = functional.handler_transport()

    def ignore_input(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        forwarded = (
            {key: value for key, value in payload.items() if key != "input"}
            if "command" in payload
            else payload
        )
        result: tuple[int, str] = call(operation, forwarded)
        return result

    evidence = functional.run(ignore_input)

    assert evidence.outcome == "fail"
    assert evidence.comparisons["both_keys"] is False


@pytest.mark.parametrize(
    "true_streaming,async_mode", [(False, False), (False, True), (True, False), (True, True)]
)
def test_functional_stream_matches_direct_upstream(
    functional: ModuleType, true_streaming: bool, async_mode: bool
) -> None:
    if true_streaming:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    call = functional.stream_transport(
        functional.workflow().my_workflow,
        native_json=True,
        true_streaming=true_streaming,
        async_mode=async_mode,
    )
    assert functional.stream_parity(call)["outcome"] == "pass"


@pytest.mark.parametrize("corruption", ["value", "terminal"])
def test_functional_stream_corruption_fails_comparison(
    functional: ModuleType, corruption: str
) -> None:
    call = functional.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        return status, body.replace("6", "9") if corruption == "value" else body.replace(
            "event: end", "event: data"
        )

    assert functional.stream_parity(corrupt)["outcome"] == "fail"
