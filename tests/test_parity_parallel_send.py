from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib
import json
import os
from pathlib import Path
import socket
from threading import Event
from types import ModuleType
from unittest.mock import Mock

from langchain_core.runnables import RunnableLambda
from langchain_core.tracers.context import tracing_v2_callback_var, tracing_v2_enabled
from langchain_core.tracers.langchain import LangChainTracer
from langsmith import tracing_context
from pydantic import JsonValue
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def parallel(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("AFLG_PARITY_LANE", "candidate")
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
        None,
        "missing-host",
        "causality",
        "fingerprint",
        "skipped",
        "provenance",
        "empty-worker",
        "python",
        "azure-functions-langgraph",
        "lane",
    ],
)
def test_parallel_shared_report_requires_complete_host_evidence(
    parallel: ModuleType, tmp_path: Path, mutation: str | None
) -> None:
    # Given real handler comparisons with simulated provenance for this policy-only test.
    runner = importlib.import_module("certify_parity")
    report = importlib.import_module("parity_report")
    example = "official_langgraph_parallel"
    directory = tmp_path / example
    directory.mkdir()
    handler = runner.run(example)
    hosted = runner.run(example, parallel.handler_transport()).model_dump(mode="json")
    if mutation in {"python", "azure-functions-langgraph"}:
        hosted["environment"].pop(mutation)
    if mutation == "lane":
        hosted["environment"]["artifact_lane"] = "published"
    hosted["environment"].update(
        worker_versions=json.dumps(hosted["environment"]),
        core_tools="test",
        azurite="test",
        cleanup="test",
    )
    if mutation == "empty-worker":
        hosted["environment"] = {
            "worker_versions": "{}",
            "core_tools": "test",
            "azurite": "test",
            "cleanup": "test",
            "artifact_lane": "candidate",
        }
    match mutation:
        case "causality":
            hosted["comparisons"]["hosted_causal_order"] = False
        case "fingerprint":
            hosted["fingerprints"]["hosted"] = "different"
        case "skipped":
            hosted["outcome"] = "skipped"
        case "provenance":
            hosted["environment"].pop("worker_versions")
    (directory / "parity.json").write_text(handler.model_dump_json())
    if mutation != "missing-host":
        (directory / "local-host.json").write_text(json.dumps(hosted))
    lane = "minimum" if handler.environment["langgraph"] == "1.0.0" else "current"
    # When aggregating, then only complete matching evidence passes.
    assert report.manifest_report(
        tmp_path, (example,), True, dependencies=lane, artifact_lane="candidate"
    ) is (mutation is None)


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
    if mutation == "delimiter":
        with pytest.raises(RuntimeError, match="unterminated"):
            parallel.run(corrupt)
    else:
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
    source.write_text(
        parallel.SOURCE.read_text(encoding="utf-8").replace("operator.add", "operator.mul")
    )
    monkeypatch.setattr(parallel, "SOURCE", source)
    # When loading it, then provenance verification fails before registration.
    with pytest.raises(RuntimeError, match="fixture changed"):
        parallel.graph()


@pytest.mark.parametrize(
    "flags",
    [
        ("LANGSMITH_TRACING",),
        ("LANGSMITH_TRACING_V2",),
        ("LANGCHAIN_TRACING_V2",),
        ("LANGCHAIN_TRACING",),
        ("LANGCHAIN_HANDLER", "LANGSMITH_TRACING"),
        ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"),
    ],
)
def test_parallel_stays_offline_when_tracing_is_enabled(
    parallel: ModuleType, monkeypatch: pytest.MonkeyPatch, flags: tuple[str, ...]
) -> None:
    # Given inherited tracing settings, prohibit tracer construction and network access.
    for flag in flags:
        monkeypatch.setenv(flag, "true")
    tracer = Mock(side_effect=AssertionError("offline runner constructed a tracer"))
    network = Mock(side_effect=AssertionError("offline runner opened a connection"))
    monkeypatch.setattr("langchain_core.tracers.langchain.LangChainTracer.__init__", tracer)
    monkeypatch.setattr(socket.socket, "connect", network)
    environment = dict(os.environ)

    # When both native and hosted paths run inside an already enabled tracing context.
    with tracing_context(enabled=True):
        evidence = parallel.run()

    # Then real execution succeeds without tracing or network access and restores settings.
    assert evidence.outcome == "pass"
    tracer.assert_not_called()
    network.assert_not_called()
    assert dict(os.environ) == environment


def test_parallel_ignores_inherited_langchain_tracer(
    parallel: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an explicit LangChain tracer, intercept every upload at its client boundary.
    client = Mock()
    network = Mock(side_effect=AssertionError("offline runner opened a connection"))
    monkeypatch.setattr(socket.socket, "connect", network)
    with tracing_v2_enabled(client=client) as tracer:
        # When parity runs, its scope must suppress even an existing callback.
        evidence = parallel.run()
        assert tracing_v2_callback_var.get() is tracer

    # Then neither native nor hosted execution submitted traces or opened sockets.
    assert evidence.outcome == "pass"
    client.create_run.assert_not_called()
    client.update_run.assert_not_called()
    network.assert_not_called()


def test_parallel_executes_verified_bytes_when_fixture_changes_after_read(
    parallel: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given a pinned fixture replaced immediately after its bytes have been read.
    source = tmp_path / "source.txt"
    source.write_bytes(parallel.SOURCE.read_bytes())
    monkeypatch.setattr(parallel, "SOURCE", source)
    read_bytes = Path.read_bytes
    reads = []

    def replace_after_read(path: Path) -> bytes:
        data = read_bytes(path)
        if path == source:
            reads.append(path)
            source.write_bytes(b'raise RuntimeError("unverified source executed")\n')
        return data

    monkeypatch.setattr(Path, "read_bytes", replace_after_read)

    # When loading the graph, only the already verified snapshot may execute.
    graph = parallel.graph()

    # Then the original graph still executes, without reopening the changed fixture.
    assert graph.invoke({"topic": "jokes"}, {})["best_selected_joke"] == "penguins"
    assert reads == [source]


def test_parallel_ignores_parent_runnable_tracer(parallel: ModuleType) -> None:
    client = Mock()
    tracer = LangChainTracer(client=client)
    calls = []

    def invoke(_: str) -> str:
        before = client.create_run.call_count, client.update_run.call_count
        result = parallel.run()
        calls.append((before, (client.create_run.call_count, client.update_run.call_count)))
        assert result.outcome == "pass"
        return "pass"

    result = RunnableLambda(invoke).invoke("parity", config={"callbacks": [tracer]})

    assert result == "pass"
    assert len(calls) == 1
    assert calls[0][0] == calls[0][1]


def test_parallel_serializes_tracing_overrides(
    parallel: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    offline = importlib.import_module("parity_cases.offline")
    monkeypatch.setenv("LANGCHAIN_HANDLER", "true")
    entered = Event()
    release = Event()
    attempted = Event()

    def first() -> None:
        with offline.offline_execution():
            entered.set()
            assert release.wait(10)
            assert os.environ["LANGCHAIN_HANDLER"] == "false"

    def second() -> None:
        attempted.set()
        with offline.offline_execution():
            assert os.environ["LANGCHAIN_HANDLER"] == "false"
            os.environ["PARALLEL_UNRELATED_SETTING"] = "preserved"

    monkeypatch.delenv("PARALLEL_UNRELATED_SETTING", raising=False)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first_result = pool.submit(first)
        assert entered.wait(10)
        second_result = pool.submit(second)
        try:
            assert attempted.wait(10)
        finally:
            release.set()
        first_result.result(timeout=10)
        second_result.result(timeout=10)

    assert os.environ["LANGCHAIN_HANDLER"] == "true"
    assert os.environ.pop("PARALLEL_UNRELATED_SETTING") == "preserved"
