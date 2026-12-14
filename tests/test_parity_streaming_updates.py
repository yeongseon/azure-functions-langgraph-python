from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def streaming(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    spec = importlib.util.spec_from_file_location(
        "_test_streaming_parity", ROOT / "scripts/parity_cases/streaming_updates.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_streaming_matches_native_without_invoke(streaming: ModuleType) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    # Given the original official graph, not an invoke-based substitute.
    # When both registered stream handlers consume the same updates/v2 inputs.
    report = streaming.run()
    # Then both transports preserve the native events or explicitly block old LangGraph.
    assert report.outcome in {"pass", "blocked"}
    if report.outcome == "pass":
        assert all(report.comparisons.values())
        assert report.fingerprints["native"] == report.fingerprints["hosted"]
    else:
        assert "lacks stream version=v2" in report.blocked_reason


def test_ignored_version_keyword_is_blocked(
    streaming: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    # Given a graph accepting version but emitting legacy updates.
    legacy = list(streaming.graph().stream({"topic": "ice cream"}, stream_mode="updates"))
    monkeypatch.setattr(
        streaming, "graph", lambda: SimpleNamespace(stream=lambda *args, **kwargs: iter(legacy))
    )
    # When probing emitted behavior, then accepting the keyword cannot imply v2 support.
    assert streaming.stream_v2_blocker() == (
        "blocked: installed LangGraph lacks stream version=v2 envelopes (type/ns/data)"
    )


@pytest.mark.parametrize(
    "mutation", ["payload", "order", "terminal", "event", "missing", "error", "delimiter"]
)
def test_mismatched_stream_never_passes(streaming: ModuleType, mutation: str) -> None:
    # Given a real transport with corrupted stream evidence.
    blocker = streaming.stream_v2_blocker()
    if blocker is not None:
        pytest.skip(blocker)
    original = streaming.buffered_transport()

    def corrupt(operation: str, payload: dict[str, Any]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if status != 200 or operation != "stream":
            return status, body
        frames = body.strip().split("\n\n")
        if mutation == "payload":
            body = body.replace("ice cream and cats", "wrong topic")
        elif mutation == "order":
            body = "\n\n".join(reversed(frames)) + "\n\n"
        elif mutation == "terminal":
            body = "\n\n".join(frames[:-1]) + "\n\n"
        elif mutation == "event":
            body = body.replace("event: data", "event: updates")
        elif mutation == "missing":
            body = "event: end\ndata: {}\n\n"
        elif mutation == "delimiter":
            body = body[:-1]
        else:
            body = body.replace("stream processing failed", "wrong error")
        return status, body

    # When comparing those events, then no mutation can pass.
    if mutation == "delimiter":
        with pytest.raises(RuntimeError, match="unterminated"):
            streaming.run(corrupt)
    else:
        assert streaming.run(corrupt).outcome == "fail"


@pytest.mark.parametrize("transport", ["buffered_transport", "true_transport"])
@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("bound", [False, True])
def test_multi_mode_nested_messages_match_upstream(
    streaming: ModuleType, transport: str, async_mode: bool, bound: bool
) -> None:
    # Given real nested LangGraph execution with a deterministic fake chat model.
    if transport == "true_transport":
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    modes = importlib.import_module("parity_cases.streaming_modes")
    call = getattr(streaming, transport)(async_mode=async_mode, bound=bound)
    # When driving registered handlers, then v1 arrays/v2 envelopes retain order and namespaces.
    checks = modes.mode_checks(call, async_mode=async_mode, bound=bound)
    assert checks
    assert all(checks.values())


@pytest.mark.parametrize(
    "mutation",
    [
        "namespace",
        "message",
        "custom",
        "order",
        "types",
        "payload-id",
        "split-namespace",
        "tool-args",
        "tool-id",
    ],
)
def test_multi_mode_trace_detects_lost_structure(streaming: ModuleType, mutation: str) -> None:
    # Given valid streams with one independently meaningful corruption.
    modes = importlib.import_module("parity_cases.streaming_modes")
    original = streaming.buffered_transport()

    def corrupt(operation: str, payload: dict[str, Any]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if mutation == "namespace":
            body = body.replace("child:", "lost:")
        elif mutation == "split-namespace":
            import re

            body = re.sub(
                r"child:[0-9a-f-]{36}", "child:00000000-0000-0000-0000-000000000003", body, count=1
            )
        elif mutation == "message":
            body = body.replace('"content": "h"', '"content": "wrong"')
        elif mutation == "tool-args":
            body = body.replace("Seoul", "wrong")
        elif mutation == "tool-id":
            body = body.replace("weather-call", "wrong")
        elif mutation == "custom":
            body = body.replace('"progress": [1, true, null]', '"progress": "lost"')
        elif mutation == "types":
            body = body.replace('"progress": [1, true, null]', '"progress": [true, 1, null]')
        elif mutation == "payload-id":
            body = body.replace(
                "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
            )
        else:
            frames = body.strip().split("\n\n")
            body = "\n\n".join([*reversed(frames[:-1]), frames[-1]]) + "\n\n"
        return status, body

    # When comparing, then the corruption must fail rather than normalize away.
    assert not all(modes.mode_checks(corrupt).values())


def test_published_baseline_does_not_require_candidate_stream_options(
    streaming: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    if streaming.stream_v2_blocker() is not None:
        pytest.skip("original v2 baseline unavailable")
    original = streaming.buffered_transport()

    def legacy(operation: str, payload: dict[str, Any]) -> tuple[int, str]:
        if operation == "stream-modes":
            return 422, "unsupported"
        status, body = original(operation, payload)
        return status, body

    monkeypatch.setenv("AFLG_PARITY_LANE", "published")
    assert streaming.run(legacy).outcome == "pass"
    monkeypatch.setenv("AFLG_PARITY_LANE", "candidate")
    assert streaming.run(legacy).outcome == "fail"


def test_normalization_preserves_ordinary_update_ids(streaming: ModuleType) -> None:
    modes = importlib.import_module("parity_cases.streaming_modes")
    events = [
        [
            "updates",
            {
                "chat": {
                    "audit": {"type": "ai", "data": {"id": "00000000-0000-0000-0000-000000000001"}}
                }
            },
        ]
    ]
    assert modes.normalize(events) == events


@pytest.mark.parametrize(
    "filename", [None, "parity.json", "local-host.json", "local-host-true.json"]
)
def test_missing_transport_evidence_is_blocked(
    streaming: ModuleType, tmp_path: Path, filename: str | None
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    # Given all evidence except one requested transport.
    report = importlib.import_module("parity_report")
    directory = tmp_path / streaming.EXAMPLE
    directory.mkdir()
    baseline = streaming.run()
    for name in {"parity.json", "local-host.json", "local-host-true.json"} - {filename}:
        evidence = baseline.model_dump(mode="json")
        if name != "parity.json":
            evidence["level"] = "local-host"
            if evidence["outcome"] == "blocked":
                evidence["diagnostics"]["http_v2_rejection"] = {"hosted": True}
                evidence["diagnostics"]["legacy_v1_delivery"] = {
                    "delivery_gate": True,
                    "delivery_complete": True,
                }
            else:
                evidence["comparisons"].pop("true_events", None)
                evidence["comparisons"].pop("unsupported_v3_true_rejected", None)
                evidence["comparisons"].update(delivery_gate=True, delivery_complete=True)
            evidence["environment"].update(
                worker_versions=json.dumps(evidence["environment"]),
                core_tools="test",
                azurite="test",
                cleanup="test",
            )
            evidence["environment"]["transport"] = (
                "true HTTP streaming" if name == "local-host-true.json" else "buffered SSE"
            )
        (directory / name).write_text(json.dumps(evidence))
    # When reporting the selected local-host case, then missing evidence blocks it.
    lane = "minimum" if baseline.environment["langgraph"] == "1.0.0" else "current"
    assert report.manifest_report(tmp_path, (streaming.EXAMPLE,), True, dependencies=lane) is (
        filename is None
    )
    result = json.loads((tmp_path / "parity-summary.json").read_text(encoding="utf-8"))
    case = next(row for row in result["cases"] if row["id"] == "streaming-updates")
    assert case["status"] == (
        "local-host verified" if filename is None and lane == "current" else "blocked"
    )


def test_sse_field_names_preserve_leading_whitespace(streaming: ModuleType) -> None:
    assert streaming.parse_sse(" event: end\ndata: {}\n\n") == [{"event": "message", "data": {}}]


@pytest.mark.parametrize("suffix", ["event: data\ndata: {", "event: data\ndata: {}\n"])
def test_sse_rejects_partial_frame_after_end(streaming: ModuleType, suffix: str) -> None:
    # Given a valid end followed by an incomplete frame, no consumer may drop the suffix.
    with pytest.raises(RuntimeError, match="unterminated"):
        streaming.parse_sse("event: end\ndata: {}\n\n" + suffix)


@pytest.mark.parametrize(
    "mutation", ["empty", "legacy-v2", "mode", "namespace", "tool-chunks", "text-chunks"]
)
def test_matching_incomplete_supplemental_traces_fail(
    streaming: ModuleType, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    modes = importlib.import_module("parity_cases.streaming_modes")
    payload = next(
        p
        for p in modes.payloads()
        if p.get("version") is None
        and isinstance(p["stream_mode"], list)
        and "messages" in p["stream_mode"]
    )
    events = modes.native(payload)
    if mutation == "empty":
        events = []
    elif mutation == "legacy-v2":
        payload = {**payload, "version": "v2"}
    elif mutation == "mode":
        events = [event for event in events if event[1] != "custom"]
    elif mutation == "namespace":
        events = [[[], *event[1:]] for event in events]
    elif mutation == "tool-chunks":
        for event in events:
            if event[1] == "messages":
                event[2][0]["data"]["tool_call_chunks"] = []
    else:
        events = [
            event
            for event in events
            if event[1] != "messages" or not event[2][0]["data"]["content"]
        ]
    monkeypatch.setattr(modes, "payloads", lambda: [payload])
    monkeypatch.setattr(modes, "native", lambda *args, **kwargs: events)
    body = (
        "".join(f"event: data\ndata: {json.dumps(event)}\n\n" for event in events)
        + "event: end\ndata: {}\n\n"
    )
    # When native and HTTP traces share the same regression, scenario expectations still fail.
    assert not all(modes.mode_checks(lambda *args: (200, body)).values())


@pytest.mark.parametrize("transport", ["buffered_transport", "true_transport"])
def test_handler_accepting_v3_fails_certification(
    streaming: ModuleType, monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    original = getattr(streaming, transport)()

    def accepts_v3(operation: str, payload: dict[str, Any]) -> tuple[int, str]:
        return (
            (200, "event: end\ndata: {}\n\n")
            if payload.get("version") == "v3"
            else original(operation, payload)
        )

    monkeypatch.setattr(streaming, transport, lambda: accepts_v3)
    assert streaming.run().outcome == "fail"


@pytest.mark.parametrize("transport", ["true HTTP streaming", "buffered SSE"])
def test_buffered_evidence_cannot_impersonate_true_streaming(
    streaming: ModuleType, tmp_path: Path, transport: str
) -> None:
    pytest.importorskip("azurefunctions.extensions.http.fastapi")
    if streaming.stream_v2_blocker() is not None:
        pytest.skip("v2 transport reports unavailable; minimum reports tested separately")
    # Given valid reports but the same buffered transport in both host files.
    report = importlib.import_module("parity_report")
    directory = tmp_path / streaming.EXAMPLE
    directory.mkdir()
    data = streaming.run().model_dump(mode="json")
    (directory / "parity.json").write_text(json.dumps(data))
    data["level"] = "local-host"
    data["comparisons"].pop("true_events", None)
    data["comparisons"].pop("unsupported_v3_true_rejected", None)
    data["comparisons"].update(delivery_gate=True, delivery_complete=True)
    data["environment"]["transport"] = "buffered SSE"
    data["environment"].update(
        worker_versions=json.dumps(data["environment"]),
        core_tools="test",
        azurite="test",
        cleanup="test",
    )
    for name in ("local-host.json", "local-host-true.json"):
        if name == "local-host-true.json":
            data["environment"]["transport"] = transport
        (directory / name).write_text(json.dumps(data))
    # When aggregating, then buffered SSE cannot prove true-streaming coverage.
    assert report.manifest_report(tmp_path, (streaming.EXAMPLE,), True) is (
        transport == "true HTTP streaming"
    )


def test_delivery_gate_holds_second_node_until_client_releases(streaming: ModuleType) -> None:
    from concurrent.futures import ThreadPoolExecutor

    delivery = importlib.import_module("parity_cases.streaming_delivery")
    gate = delivery.DeliveryGate()
    graph = streaming.graph().with_config(callbacks=[gate])
    # Given unchanged graph logic with a callback gate at the second node.
    with ThreadPoolExecutor(max_workers=1) as pool:
        iterator = graph.stream({"topic": "ice cream"}, stream_mode="updates")
        first = next(iterator)
        future = pool.submit(list, iterator)
        try:
            # When the second node starts, it cannot complete before release.
            assert gate.entered.wait(5)
            assert not future.done()
            assert first == {"refine_topic": {"topic": "ice cream and cats"}}
        finally:
            gate.released.set()
        # Then the original final update is retained after release.
        assert future.result(timeout=5) == [
            {"generate_joke": {"joke": "This is a joke about ice cream and cats"}}
        ]
