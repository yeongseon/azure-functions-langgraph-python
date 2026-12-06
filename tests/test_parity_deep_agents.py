from __future__ import annotations

from collections.abc import Iterator
import importlib
from importlib.metadata import PackageNotFoundError, requires, version
import json
from pathlib import Path
import socket
from types import ModuleType
from unittest.mock import Mock

from packaging.requirements import Requirement
from pydantic import JsonValue
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def deep(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    try:
        dependencies = requires("deepagents") or []
    except PackageNotFoundError:
        pytest.skip("optional Deep Agents is not installed")
        raise
    for requirement in map(Requirement, dependencies):
        if requirement.name == "langgraph" and version("langgraph") not in requirement.specifier:
            pytest.skip("optional Deep Agents requires another LangGraph version")
    pytest.importorskip("deepagents")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("parity_cases.deep_agents")


def test_research_tool_and_state_roundtrip_matches_handlers(deep: ModuleType) -> None:
    # Given the official quickstart with safe provider/service substitutions.
    # When native and registered handlers execute the same compiled graph.
    evidence = deep.run()
    # Then complete output state and ordered values agree, including real file readback.
    assert evidence.outcome == "pass"
    assert evidence.comparisons == {"0:output": True, "0:error": True, "0:events": True}
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]


@pytest.mark.parametrize("field", ["created_at", "modified_at"])
@pytest.mark.parametrize("value", [20261205, "2026-12-05", "2026-12-05T12:00:00"])
def test_malformed_hosted_file_time_cannot_pass(
    deep: ModuleType, field: str, value: JsonValue
) -> None:
    # Given real handlers with one malformed file timestamp in the hosted output.
    original = deep.handler_transport(deep.graph())

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke":
            result = json.loads(body)
            result["output"]["files"][deep.FILE][field] = value
            body = json.dumps(result)
        return status, body

    # When collecting parity, then malformed state is rejected before normalization.
    with pytest.raises(ValueError, match="timezone-bearing datetime string"):
        deep.run(corrupt)


@pytest.mark.parametrize("field", ["created_at", "modified_at"])
@pytest.mark.parametrize(
    "malformed_offset",
    [
        "2026-12-05T12:00:00+00:99",
        "2026-12-05T12:00:00+24:00",
        "2026-12-05T12:00:00-00:60",
        "2026-12-05T12:00:00+12:99",
        "2026-12-05T12:00:00+0:00",
        "2026-12-05T12:00:00-5:00",
        "2026-12-05T12:00:00-24:00",
        "2026-12-05T12:00:00+00:60",
    ],
)
def test_malformed_utc_offset_cannot_pass(
    deep: ModuleType, field: str, malformed_offset: str
) -> None:
    # Given real handlers with one corrupted UTC offset in the hosted file timestamp.
    # Offset values like +00:99 (minutes out of range) or +24:00 (hours out of range)
    # must be rejected strictly, not normalized identically to valid values.
    original = deep.handler_transport(deep.graph())

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke":
            result = json.loads(body)
            result["output"]["files"][deep.FILE][field] = malformed_offset
            body = json.dumps(result)
        return status, body

    # When collecting parity, then invalid offset syntax is rejected with explicit error.
    with pytest.raises(ValueError, match="invalid UTC offset syntax"):
        deep.run(corrupt)


@pytest.mark.parametrize("field", ["created_at", "modified_at"])
@pytest.mark.parametrize(
    "valid_timestamp",
    [
        "2026-12-05T12:00:00Z",
        "2026-12-05T12:00:00+05:30",
    ],
)
def test_valid_complete_timestamps_normalize_correctly(
    deep: ModuleType, field: str, valid_timestamp: str
) -> None:
    # Given real handlers with valid, complete UTC offset timestamps in hosted output.
    original = deep.handler_transport(deep.graph())

    def set_timestamp(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke":
            result = json.loads(body)
            result["output"]["files"][deep.FILE][field] = valid_timestamp
            body = json.dumps(result)
        return status, body

    # When collecting parity, then valid timestamps are accepted and normalized.
    evidence = deep.run(set_timestamp)
    assert evidence.outcome == "pass"
    # Verification: the timestamp was normalized to the sentinel value
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]


@pytest.mark.parametrize(
    "mutation", ["arguments", "linkage", "state", "readback", "end", "delimiter"]
)
def test_changed_hosted_research_fails(deep: ModuleType, mutation: str) -> None:
    # Given real registered handlers, not a canned successful report.
    original = deep.handler_transport(deep.graph())

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke":
            result = json.loads(body)
            match mutation:
                case "arguments":
                    result["output"]["messages"][3]["data"]["tool_calls"][0]["args"]["content"] = (
                        "wrong"
                    )
                case "linkage":
                    result["output"]["messages"][4]["data"]["tool_call_id"] = "wrong"
                case "state":
                    result["output"]["files"][deep.FILE]["content"] = "wrong"
            body = json.dumps(result)
        if operation == "stream":
            match mutation:
                case "readback":
                    frames = deep.parse_sse(body)
                    for frame in frames:
                        if frame["event"] == "data":
                            for message in frame["data"]["messages"]:
                                if (
                                    message["type"] == "tool"
                                    and message["data"].get("name") == "read_file"
                                ):
                                    message["data"]["content"] = "wrong"
                    body = "".join(
                        f"event: {frame['event']}\ndata: {json.dumps(frame['data'])}\n\n"
                        for frame in frames
                    )
                case "end":
                    body = body.removesuffix("event: end\ndata: {}\n\n")
                case "delimiter":
                    body = body.rstrip("\n")
        return status, body

    # When one observable output is corrupted, then the appropriate comparison fails.
    if mutation == "delimiter":
        # The strict SSE parser rejects unterminated frames at parse time.
        # skip evidence assertions and verify parser rejection is preserved.
        with pytest.raises(RuntimeError, match="unterminated SSE frame"):
            deep.run(corrupt)
    else:
        evidence = deep.run(corrupt)
        assert evidence.outcome == "fail"
        field = "output" if mutation in {"arguments", "linkage", "state"} else "events"
        assert evidence.comparisons[f"0:{field}"] is False


def test_research_never_connects_or_opens_host_backend(
    deep: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deepagents.backends import FilesystemBackend

    # Given inherited tracing and guards against network or a host-filesystem backend.
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")

    def forbidden(*args: JsonValue, **kwargs: JsonValue) -> None:
        pytest.fail("offline research attempted unsafe access")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(FilesystemBackend, "__init__", forbidden)
    # When the full tool loop runs, then state writes remain in memory and offline.
    assert deep.run().outcome == "pass"


def test_source_drift_cannot_produce_research_evidence(
    deep: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given altered official construction.
    source = tmp_path / "changed.txt"
    source.write_bytes(deep.SOURCE.read_bytes().replace(b"internet_search", b"other_search"))
    monkeypatch.setattr(deep, "SOURCE", source)
    # When loaded, then drift fails before any graph execution.
    with pytest.raises(RuntimeError, match="fixture changed"):
        deep.graph()


@pytest.fixture
def offline_research(deep: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")

    forbidden = Mock(side_effect=AssertionError("offline negative test initialized a live tracer"))
    monkeypatch.setattr("langchain_core.tracers.langchain.LangChainTracer.__init__", forbidden)
    with deep.offline_execution():
        yield
    forbidden.assert_not_called()


def test_empty_native_research_stream_cannot_pass(
    deep: ModuleType, monkeypatch: pytest.MonkeyPatch, offline_research: None
) -> None:
    # Given working invoke but no native stream events.
    compiled = deep.graph()
    monkeypatch.setattr(compiled, "stream", lambda *args, **kwargs: iter(()))
    # When collected, then invoke alone cannot certify stream behavior.
    with pytest.raises(RuntimeError, match="native values stream is empty"):
        deep.native(compiled)


def test_final_only_native_research_stream_cannot_pass(
    deep: ModuleType, monkeypatch: pytest.MonkeyPatch, offline_research: None
) -> None:
    # Given an actual graph whose stream drops every intermediate tool transition.
    compiled = deep.graph()
    actual_output = compiled.invoke(deep.payloads()[0]["input"], {})
    monkeypatch.setattr(compiled, "invoke", lambda *args, **kwargs: actual_output)
    original = compiled.stream

    def final_only(
        input: dict[str, JsonValue], config: dict[str, JsonValue], *, stream_mode: str
    ) -> Iterator[JsonValue]:
        yield list(original(input, config, stream_mode=stream_mode))[-1]

    monkeypatch.setattr(compiled, "stream", final_only)
    # When collecting native evidence, then matching final output alone is insufficient.
    with pytest.raises(RuntimeError, match="lost research transitions"):
        deep.native(compiled)
