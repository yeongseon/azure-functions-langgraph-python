from __future__ import annotations

from collections.abc import Callable
import hashlib
import importlib
import json
from pathlib import Path
import shlex
from types import ModuleType

from pydantic import JsonValue
import pytest

from tests.test_parity_streaming_updates import streaming as streaming


def test_ci_commands_preserve_complete_parity_selection() -> None:
    workflow = pytest.importorskip("yaml").safe_load(
        (Path(__file__).resolve().parents[1] / ".github/workflows/ci-test.yml").read_text()
    )
    for job in ("examples-published-onboarding", "examples-candidate-wheel"):
        lanes = []
        for step in workflow["jobs"][job]["steps"]:
            command = step.get("run", "")
            if "CERTIFY_ARGS=" not in command or "--parity" not in command:
                continue
            argument = next(
                token for token in shlex.split(command) if token.startswith("CERTIFY_ARGS=")
            )
            assert "\n" not in argument
            tokens = shlex.split(argument.removeprefix("CERTIFY_ARGS="))
            assert "--ci-roster" in tokens
            assert {token for token in tokens if token.startswith("official_langgraph_")} == {
                "official_langgraph_basic",
                "official_langgraph_calculator",
                "official_langgraph_parallel",
                "official_langgraph_streaming",
            }
            lanes.append(tokens[tokens.index("--dependencies") + 1])
        assert sorted(lanes) == ["current", "minimum"]


@pytest.mark.parametrize(
    "omitted", [None, "official_langgraph_parallel", "official_langgraph_streaming"]
)
def test_ci_roster_rejects_missing_cases(streaming: ModuleType, omitted: str | None) -> None:
    runner = importlib.import_module("certify_primary_examples")
    policy = importlib.import_module("parity_policy")
    arguments = ["published", "--parity", "--ci-roster", "--output-dir", "/unused", "--examples"]
    arguments.extend(sorted(policy.CI_ROSTER - {omitted}))
    if omitted is None:
        assert set(runner.parse_args(arguments).examples) == policy.CI_ROSTER
    else:
        with pytest.raises(SystemExit):
            runner.parse_args(arguments)


@pytest.mark.parametrize("mutation", [None, "missing", "failed", "version", "lane", "inputs"])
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
    (directory / "parity.json").write_text(json.dumps(data))
    lane = "minimum" if data["environment"]["langgraph"] == "1.0.0" else "current"
    # When aggregating a candidate, then legacy-only or missing comparisons cannot pass.
    assert report.manifest_report(
        tmp_path, (streaming.EXAMPLE,), False, dependencies=lane, artifact_lane="candidate"
    ) is (mutation is None)


@pytest.mark.parametrize("mutation", [None, "missing-host", "failed-host", "probe"])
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
    supplement = data["diagnostics"]["supplemental_fake_model"]
    for key in ("multi_mode_events", "multi_mode_true_events"):
        supplement[key] = {
            name: passed for name, passed in supplement[key].items() if not name.startswith("v2:")
        }
    supplement.update(unsupported_v2_rejected=True, unsupported_v2_true_rejected=True)
    (directory / "parity.json").write_text(json.dumps(data))
    data["level"] = "local-host"
    supplement.pop("multi_mode_true_events")
    supplement.pop("unsupported_v2_true_rejected")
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
        (directory / filename).write_text(json.dumps(data))
    # When aggregating, then the handler blocker cannot excuse a missing or bad host result.
    assert report.manifest_report(
        tmp_path, (streaming.EXAMPLE,), True, dependencies="minimum", artifact_lane="candidate"
    ) is (mutation is None)


def test_minimum_v2_silently_downgraded_response_fails(streaming: ModuleType) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    if streaming.stream_v2_blocker() is None:
        pytest.skip("requires the minimum LangGraph v2 blocker")
    transport: Callable[[str, dict[str, JsonValue]], tuple[int, str]] = (
        streaming.buffered_transport()
    )

    def downgraded(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation == "stream" and payload.get("version") == "v2":
            return transport(operation, {**payload, "version": "v1"})
        return transport(operation, payload)

    assert streaming.run(downgraded).outcome == "fail"
