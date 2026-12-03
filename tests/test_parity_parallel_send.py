from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import ModuleType

from pydantic import JsonValue
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def parallel(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    return importlib.import_module("parity_cases.parallel_send")


def test_parallel_matches_native_output_reducer_state_and_causality(parallel: ModuleType) -> None:
    # Given the unchanged official Send graph and independent registered handlers.
    # When invoke, values and updates are compared through the real request contract.
    evidence = parallel.run()
    # Then reducer multiplicity, state and causal phases agree without model substitution.
    assert evidence.outcome == "pass"
    assert all(evidence.comparisons.values())
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]


@pytest.mark.parametrize(
    "mutation",
    [
        "invoke",
        "state",
        "worker",
        "missing",
        "duplicate",
        "early",
        "end",
        "error",
        "delimiter",
        "prefix",
        "line_separator",
    ],
)
def test_corrupt_hosted_parallel_result_never_passes(parallel: ModuleType, mutation: str) -> None:
    # Given an actual handler transport, with one observable contract corrupted.
    original = parallel.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke" and mutation == "invoke":
            parsed = json.loads(body)
            parsed["output"]["jokes"] = parsed["output"]["jokes"][:-1]
            return status, json.dumps(parsed)
        if operation != "stream":
            return status, body
        if mutation == "delimiter":
            return status, body[:-1]
        if mutation == "prefix":
            return status, " " + body
        if mutation == "line_separator":
            return status, body.replace("event: end\ndata:", "event: end\vdata:")
        frames = body.strip().split("\n\n")
        if payload["stream_mode"] == "values" and mutation == "state":
            frames[-2] = frames[-2].replace('"penguins"', '"wrong"')
        if payload["stream_mode"] == "updates":
            match mutation:
                case "worker":
                    frames[1] = frames[1].replace("jokes", "wrong")
                case "missing":
                    frames.pop(1)
                case "duplicate":
                    frames[2] = frames[1]
                case "early":
                    frames[1], frames[4] = frames[4], frames[1]
                case "end":
                    frames.pop()
                case "error":
                    frames.insert(-1, 'event: error\ndata: {"error":"failure","request_id":"x"}')
        return status, "\n\n".join(frames) + "\n\n"

    # When mismatched hosted evidence is compared, then it cannot count as parity.
    assert parallel.run(corrupt).outcome == "fail"


def test_parallel_sibling_permutations_preserve_parity(parallel: ModuleType) -> None:
    # Given a real transport whose sibling completion and reducer contribution order differ.
    original = parallel.handler_transport()

    def permute(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke":
            parsed = json.loads(body)
            parsed["output"]["jokes"].reverse()
            return status, json.dumps(parsed)
        frames = body.strip().split("\n\n")
        if payload["stream_mode"] == "updates":
            frames[1:4] = reversed(frames[1:4])
        else:
            for index in (2, 3):
                event, data = frames[index].splitlines()
                state = json.loads(data.removeprefix("data: "))
                state["jokes"].reverse()
                frames[index] = f"{event}\ndata: {json.dumps(state)}"
        return status, "\n\n".join(frames) + "\n\n"

    # When comparing, then only sibling/reducer order is ignored, not phase boundaries.
    assert parallel.run(permute).outcome == "pass"


def test_parallel_source_drift_is_rejected(
    parallel: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given a retained fixture with a changed reducer.
    source = tmp_path / "changed.txt"
    source.write_text(parallel.SOURCE.read_text().replace("operator.add", "operator.mul"))
    monkeypatch.setattr(parallel, "SOURCE", source)
    # When loading it, then provenance verification fails before registration.
    with pytest.raises(RuntimeError, match="fixture changed"):
        parallel.graph()
