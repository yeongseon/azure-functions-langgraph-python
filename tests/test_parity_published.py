from __future__ import annotations

from collections.abc import Callable
import importlib
import json
from pathlib import Path
from types import ModuleType
from typing import Literal, assert_never

from pydantic import JsonValue
import pytest

from tests.test_parity_streaming_updates import streaming as streaming

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]


@pytest.mark.parametrize("broken", [None, "buffered", "true"])
def test_published_streaming_exercises_v1_on_both_handlers(
    streaming: ModuleType, monkeypatch: pytest.MonkeyPatch, broken: str | None
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    monkeypatch.setenv("AFLG_PARITY_LANE", "published")
    calls: set[tuple[str, str]] = set()

    def released_route(original: Transport, name: str) -> Transport:
        def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
            version = str(payload.get("version"))
            calls.add((name, version))
            if version == "v2":
                return 422, "candidate contract unavailable"
            status, body = original(operation, payload)
            if name == broken:
                body = body.replace("ice cream and cats", "lost update")
            return status, body

        return call

    buffered = released_route(streaming.buffered_transport(), "buffered")
    true = released_route(streaming.true_transport(), "true")
    monkeypatch.setattr(streaming, "buffered_transport", lambda: buffered)
    monkeypatch.setattr(streaming, "true_transport", lambda: true)

    evidence = streaming.run()

    assert evidence.outcome == ("pass" if broken is None else "fail")
    assert {payload["version"] for payload in evidence.inputs} == {"v1"}
    assert calls == {(route, version) for route in ("buffered", "true") for version in ("v1", "v3")}


@pytest.mark.parametrize(
    "mutation", [None, "v2", "blocked", "missing-route", "candidate", "relabeled"]
)
def test_published_streaming_report_requires_its_own_complete_contract(
    streaming: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mutation: Literal["v2", "blocked", "missing-route", "candidate", "relabeled"] | None,
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    monkeypatch.setenv("AFLG_PARITY_LANE", "published")
    report = importlib.import_module("parity_report")
    data = streaming.run().model_dump(mode="json")
    match mutation:
        case "v2":
            data["inputs"][0]["version"] = "v2"
        case "blocked":
            data["outcome"] = "blocked"
            data["blocked_reason"] = "unexpected published blocker"
        case "missing-route":
            data["comparisons"].pop("true_events", None)
        case "relabeled":
            data["environment"]["artifact_lane"] = "candidate"
        case None | "candidate":
            pass
        case unreachable:
            assert_never(unreachable)
    directory = tmp_path / streaming.EXAMPLE
    directory.mkdir()
    (directory / "parity.json").write_text(json.dumps(data))
    dependencies = "minimum" if data["environment"]["langgraph"] == "1.0.0" else "current"

    complete = report.manifest_report(
        tmp_path,
        (streaming.EXAMPLE,),
        False,
        dependencies=dependencies,
        artifact_lane="candidate" if mutation in {"candidate", "relabeled"} else "published",
    )

    assert complete is (mutation is None)


@pytest.mark.parametrize("lane", ["published", "candidate"])
@pytest.mark.parametrize("include_functional", [False, True])
def test_ci_roster_can_promote_a_case_only_for_candidates(
    streaming: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    lane: str,
    include_functional: bool,
) -> None:
    policy = importlib.import_module("parity_policy")
    runner = importlib.import_module("certify_primary_examples")
    baseline = {"official_langgraph_basic"}
    promoted = baseline | {"official_langgraph_functional"}
    monkeypatch.setattr(policy, "CI_ROSTER", {"published": baseline, "candidate": promoted})
    arguments = [lane, "--parity", "--ci-roster", "--output-dir", "/unused"]
    if lane == "candidate":
        arguments += ["--wheel", "/unused.whl"]
    arguments += ["--examples", *sorted(promoted if include_functional else baseline)]

    if include_functional == (lane == "candidate"):
        assert runner.parse_args(arguments).examples
    else:
        with pytest.raises(SystemExit):
            runner.parse_args(arguments)
