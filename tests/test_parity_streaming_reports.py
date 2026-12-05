from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
import hashlib
import importlib
import json
from pathlib import Path
import shlex
from types import ModuleType
from typing import Any

from pydantic import JsonValue
import pytest

from tests.test_parity_streaming_updates import streaming as streaming


@pytest.mark.parametrize(
    "mutation",
    [None, "disabled", "conditional", "soft-fail", "job-disabled", "job-soft-fail", "missing-lane"],
)
def test_ci_commands_preserve_complete_parity_selection(mutation: str | None) -> None:
    workflow = pytest.importorskip("yaml").safe_load(
        (Path(__file__).resolve().parents[1] / ".github/workflows/ci-test.yml").read_text()
    )
    candidate = workflow["jobs"]["examples-candidate-wheel"]
    minimum = next(
        step for step in candidate["steps"] if "--dependencies minimum" in step.get("run", "")
    )
    if mutation == "job-disabled":
        candidate["if"] = False
    elif mutation == "job-soft-fail":
        candidate["continue-on-error"] = True
    elif mutation == "missing-lane":
        candidate["steps"].remove(minimum)
    elif mutation == "disabled":
        minimum["if"] = False
    elif mutation == "conditional":
        minimum["if"] = "${{ github.event_name == 'workflow_dispatch' }}"
    elif mutation == "soft-fail":
        minimum["continue-on-error"] = True
    with pytest.raises(AssertionError) if mutation else nullcontext():
        _assert_ci_roster(workflow)


def _assert_ci_roster(workflow: dict[str, Any]) -> None:
    for job in ("examples-published-onboarding", "examples-candidate-wheel"):
        assert workflow["jobs"][job].get("if") == "needs.changes.outputs.full_required == 'true'"
        assert workflow["jobs"][job].get("continue-on-error", False) is False
        assert job in workflow["jobs"]["ci-required"]["needs"]
        lanes = []
        for step in workflow["jobs"][job]["steps"]:
            command = step.get("run", "")
            if "CERTIFY_ARGS=" not in command or "--parity" not in command:
                continue
            assert step.get("if") in (None, "${{ !cancelled() }}")
            assert step.get("continue-on-error", False) is False
            argument = next(
                token for token in shlex.split(command) if token.startswith("CERTIFY_ARGS=")
            )
            assert "\n" not in argument
            tokens = shlex.split(argument.removeprefix("CERTIFY_ARGS="))
            assert "--ci-roster" in tokens
            published = {
                "official_langgraph_basic",
                "official_langgraph_calculator",
                "official_langgraph_parallel",
                "official_langgraph_streaming",
            }
            candidate = published | {
                "official_langgraph_functional",
                "official_langgraph_interrupt",
            }
            assert {token for token in tokens if token.startswith("official_langgraph_")} == (
                candidate if job == "examples-candidate-wheel" else published
            )
            lanes.append(tokens[tokens.index("--dependencies") + 1])
        assert sorted(lanes) == ["current", "minimum"]


@pytest.mark.parametrize(
    "lane,omitted",
    [
        ("published", None),
        ("published", "official_langgraph_parallel"),
        ("published", "official_langgraph_streaming"),
        ("candidate", None),
        ("candidate", "official_langgraph_interrupt"),
        ("candidate", "official_langgraph_functional"),
    ],
)
def test_ci_roster_rejects_missing_cases(
    streaming: ModuleType, lane: str, omitted: str | None
) -> None:
    runner = importlib.import_module("certify_primary_examples")
    policy = importlib.import_module("parity_policy")
    arguments = [lane, "--parity", "--ci-roster", "--output-dir", "/unused"]
    if lane == "candidate":
        arguments += ["--wheel", "/unused.whl"]
    arguments += ["--examples", *sorted(policy.CI_ROSTER[lane] - {omitted})]
    if omitted is None:
        assert set(runner.parse_args(arguments).examples) == policy.CI_ROSTER[lane]
    else:
        with pytest.raises(SystemExit):
            runner.parse_args(arguments)


@pytest.mark.parametrize("missing", ["python", "azure-functions-langgraph", "all"])
def test_host_provenance_requires_nonempty_versions(streaming: ModuleType, missing: str) -> None:
    policy = importlib.import_module("parity_policy")
    versions = {
        "python": "3.11.15",
        "azure-functions-langgraph": "0.16.0",
        "langgraph": "1.0.0",
        "langgraph-prebuilt": "1.0.8",
    }
    if missing == "all":
        versions.clear()
    else:
        versions[missing] = ""
    environment = {
        **versions,
        "worker_versions": json.dumps(versions),
        "core_tools": "test",
        "azurite": "test",
        "cleanup": "test",
    }
    with pytest.raises(RuntimeError, match="worker provenance"):
        policy.require_host_provenance(environment)


@pytest.mark.parametrize(
    "mutation", [None, "missing", "failed", "version", "lane", "inputs", "true-v3"]
)
def test_candidate_streaming_supplement_is_required(
    streaming: ModuleType, tmp_path: Path, mutation: str | None
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    # Given a real candidate result, including legacy mode evidence if v2 is blocked.
    report = importlib.import_module("parity_report")
    directory = tmp_path / streaming.EXAMPLE
    directory.mkdir()
    data = streaming.run().model_dump(mode="json")
    match mutation:
        case "missing":
            data["diagnostics"].pop("supplemental_fake_model")
        case "failed":
            data["diagnostics"]["supplemental_fake_model"]["multi_mode_events"] = False
        case "version":
            data["diagnostics"]["supplemental_fake_model"]["multi_mode_events"].pop(
                "v1:messages:True"
            )
        case "lane":
            data["environment"]["artifact_lane"] = "published"
        case "inputs":
            data["inputs"][0]["version"] = "v1"
        case "true-v3":
            data["diagnostics"]["supplemental_fake_model"].pop("unsupported_v3_true_rejected")
    (directory / "parity.json").write_text(json.dumps(data))
    lane = "minimum" if data["environment"]["langgraph"] == "1.0.0" else "current"
    # When aggregating a candidate, then legacy-only or missing comparisons cannot pass.
    assert report.manifest_report(
        tmp_path, (streaming.EXAMPLE,), False, dependencies=lane, artifact_lane="candidate"
    ) is (mutation is None)


@pytest.mark.parametrize("mutation", [None, "missing-host", "failed-host", "probe", "missing-v2"])
def test_minimum_blocker_does_not_skip_requested_host_reports(
    streaming: ModuleType, tmp_path: Path, mutation: str | None
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    # Given a simulated exact minimum blocker and separate passing v1 transport evidence.
    report = importlib.import_module("parity_report")
    directory = tmp_path / streaming.EXAMPLE
    directory.mkdir()
    data = streaming.run().model_dump(mode="json")
    data.update(
        outcome="blocked",
        blocked_reason=(
            "blocked: installed LangGraph lacks stream version=v2 envelopes (type/ns/data)"
        ),
        comparisons={"complete": False},
        fingerprints={
            "native": hashlib.sha256(b"[]").hexdigest(),
            "hosted": hashlib.sha256(b"[]").hexdigest(),
        },
    )
    data["environment"].update(langgraph="1.0.0", **{"langgraph-prebuilt": "1.0.8"})
    data["diagnostics"]["stream_v2_probe"] = [
        {"refine_topic": {"topic": "ice cream and cats"}},
        {"generate_joke": {"joke": "This is a joke about ice cream and cats"}},
    ]
    data["diagnostics"]["http_v2_rejection"] = {"buffered": True, "true": True}
    supplement = data["diagnostics"]["supplemental_fake_model"]
    for key in ("multi_mode_events", "multi_mode_true_events"):
        supplement[key] = {
            name: passed for name, passed in supplement[key].items() if not name.startswith("v2:")
        }
    supplement.update(unsupported_v2_rejected=True, unsupported_v2_true_rejected=True)
    (directory / "parity.json").write_text(json.dumps(data))
    data["level"] = "local-host"
    data["diagnostics"]["http_v2_rejection"] = {"hosted": True}
    supplement.pop("multi_mode_true_events")
    supplement.pop("unsupported_v2_true_rejected")
    supplement.pop("unsupported_v3_true_rejected")
    data["environment"].update(
        worker_versions=json.dumps(data["environment"]),
        core_tools="test",
        azurite="test",
        cleanup="test",
    )
    data["diagnostics"]["legacy_v1_delivery"] = {"delivery_gate": True, "delivery_complete": True}
    for filename, transport in (
        ("local-host.json", "buffered SSE"),
        ("local-host-true.json", "true HTTP streaming"),
    ):
        data["environment"]["transport"] = transport
        if filename == "local-host-true.json":
            if mutation == "missing-host":
                continue
            if mutation == "failed-host":
                supplement["multi_mode_events"] = False
            if mutation == "probe":
                data["diagnostics"]["stream_v2_probe"] = []
            if mutation == "missing-v2":
                data["diagnostics"].pop("http_v2_rejection")
        (directory / filename).write_text(json.dumps(data))
    # When aggregating, then the handler blocker cannot excuse a missing or bad host result.
    assert report.manifest_report(
        tmp_path, (streaming.EXAMPLE,), True, dependencies="minimum", artifact_lane="candidate"
    ) is (mutation is None)


def test_minimum_v2_silently_downgraded_response_fails(
    streaming: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    if streaming.stream_v2_blocker() is None:
        pytest.skip("requires the minimum LangGraph v2 blocker")
    monkeypatch.setenv("AFLG_PARITY_LANE", "candidate")
    transport: Callable[[str, dict[str, JsonValue]], tuple[int, str]] = (
        streaming.buffered_transport()
    )

    def downgraded(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation == "stream" and payload.get("version") == "v2":
            return transport(operation, {**payload, "version": "v1"})
        return transport(operation, payload)

    assert streaming.run(downgraded).outcome == "fail"


@pytest.mark.parametrize("mutation", [None, "missing", "buffered", "true"])
def test_candidate_minimum_requires_both_handler_rejections(
    streaming: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str | None
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    if streaming.stream_v2_blocker() is None:
        pytest.skip("requires the minimum LangGraph v2 blocker")
    monkeypatch.setenv("AFLG_PARITY_LANE", "candidate")
    report = importlib.import_module("parity_report")
    data = streaming.run().model_dump(mode="json")
    rejections = {"buffered": True, "true": True}
    # Given otherwise exact minimum evidence, tamper only with the hosted rejection proof.
    if mutation == "missing":
        data["diagnostics"].pop("http_v2_rejection", None)
    else:
        if mutation:
            rejections[mutation] = False
        data["diagnostics"]["http_v2_rejection"] = rejections
    directory = tmp_path / streaming.EXAMPLE
    directory.mkdir()
    (directory / "parity.json").write_text(json.dumps(data))
    # When aggregated, then blocked native support cannot excuse unexercised HTTP routes.
    assert report.manifest_report(
        tmp_path, (streaming.EXAMPLE,), False, dependencies="minimum", artifact_lane="candidate"
    ) is (mutation is None)
