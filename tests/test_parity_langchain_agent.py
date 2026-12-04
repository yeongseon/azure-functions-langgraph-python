from __future__ import annotations

from argparse import Namespace
from collections.abc import Mapping
import importlib
from importlib.metadata import PackageNotFoundError, requires, version
import json
from pathlib import Path
import socket
from types import ModuleType

from packaging.requirements import Requirement
from pydantic import JsonValue
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    try:
        dependencies = requires("langchain") or []
    except PackageNotFoundError:
        pytest.skip("optional LangChain is not installed")
    for requirement in map(Requirement, dependencies):
        if requirement.name == "langgraph" and version("langgraph") not in requirement.specifier:
            pytest.skip("installed optional LangChain requires a different LangGraph version")
    pytest.importorskip("langchain.agents")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("parity_cases.langchain_agent")


def test_agent_matches_direct_tool_loop_and_no_context_control(agent: ModuleType) -> None:
    # Given the pinned agent with a deterministic provider substitution and no context.
    # When native invoke/values and registered handlers execute the same compiled agent.
    evidence = agent.run()
    # Then complete message state and ordered events, including the no-tool control, agree.
    assert evidence.outcome == "pass"
    assert all(evidence.comparisons.values())
    assert evidence.fingerprints["native"] == evidence.fingerprints["hosted"]


@pytest.mark.parametrize(
    "mutation",
    ["arguments", "result", "linkage", "control", "end", "delimiter", "envelope", "prefix"],
)
def test_changed_hosted_agent_result_fails(agent: ModuleType, mutation: str) -> None:
    # Given a real handler transport with one independently corrupted observable result.
    original = agent.handler_transport()
    assert agent.run(original).outcome == "pass"

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = original(operation, payload)
        if operation == "invoke" and mutation in {"arguments", "control", "envelope"}:
            parsed = json.loads(body)
            messages = parsed["output"]["messages"]
            if mutation == "arguments" and len(messages) == 4:
                messages[1]["data"]["tool_calls"][0]["args"]["city"] = "wrong"
            if mutation == "control" and len(messages) == 2:
                messages[-1]["data"]["content"] = "wrong"
            if mutation == "envelope":
                parsed["output"]["messages"] = [message["data"] for message in messages]
            body = json.dumps(parsed)
        if operation == "stream":
            if mutation == "result":
                body = body.replace("It's always sunny in San Francisco!", "wrong")
            if mutation == "linkage":
                body = body.replace('"tool_call_id": "call-1"', '"tool_call_id": "wrong"')
            if mutation == "end":
                body = body.removesuffix("event: end\ndata: {}\n\n")
            if mutation == "delimiter":
                body = body.rstrip("\n")
            if mutation == "prefix":
                body = " " + body
        return status, body

    # When compared with the native execution, then corrupted evidence never passes.
    evidence = agent.run(corrupt)
    target = (
        "1:output"
        if mutation == "control"
        else "0:output"
        if mutation in {"arguments", "envelope"}
        else "0:events"
    )
    if mutation in {"delimiter", "prefix"}:
        target = "0:error"
    assert evidence.comparisons[target] is False
    assert evidence.outcome == "fail"


def test_agent_offline_scope_suppresses_inherited_tracing(
    agent: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given tracing enabled and any network connection forbidden.
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")

    def forbidden(*args: JsonValue, **kwargs: JsonValue) -> None:
        pytest.fail("offline adoption probe attempted network access")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    # When both paths execute, then the fake model and local tool stay offline.
    assert agent.run().outcome == "pass"


def test_agent_source_drift_fails_before_execution(
    agent: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given a changed upstream tool body.
    source = tmp_path / "changed.txt"
    source.write_bytes(agent.SOURCE.read_bytes().replace(b"sunny", b"rainy"))
    monkeypatch.setattr(agent, "SOURCE", source)
    # When constructing the agent, then unverified logic cannot become parity evidence.
    with pytest.raises(RuntimeError, match="fixture changed"):
        agent.graph()


def test_empty_native_stream_cannot_certify_agent(
    agent: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given the real agent invoke but an empty upstream stream.
    compiled = agent.graph()
    monkeypatch.setattr(compiled, "stream", lambda *args, **kwargs: iter(()))
    # When collecting the native baseline, then invoke alone cannot certify streaming.
    with pytest.raises(RuntimeError, match="native values stream is empty"):
        agent.native(compiled)


@pytest.mark.parametrize("explicit_header", [False, True])
def test_agent_handler_rejects_wrong_stream_media_type(
    agent: ModuleType, monkeypatch: pytest.MonkeyPatch, explicit_header: bool
) -> None:
    import azure.functions as func

    original = func.HttpResponse.__init__

    def wrong_type(
        self: func.HttpResponse,
        body: str | bytes | None = None,
        *,
        status_code: int | None = None,
        headers: Mapping[str, str] | None = None,
        mimetype: str | None = None,
        charset: str | None = None,
    ) -> None:
        effective_headers = (
            {**(headers or {}), "Content-Type": "text/plain"} if explicit_header else headers
        )
        original(
            self,
            body,
            status_code=status_code,
            headers=effective_headers,
            mimetype="text/plain"
            if not explicit_header and mimetype == "text/event-stream"
            else mimetype,
            charset=charset,
        )

    monkeypatch.setattr(func.HttpResponse, "__init__", wrong_type)
    with pytest.raises(RuntimeError, match="Content-Type mismatch"):
        agent.run()


def test_failed_host_evidence_replaces_previous_pass(agent: ModuleType, tmp_path: Path) -> None:
    host = importlib.import_module("certify_upstream_host")
    path = tmp_path / "host.json"
    path.write_text('{"outcome":"pass"}')
    args = Namespace(example="official_langchain_agent", evidence=path)
    with pytest.raises(RuntimeError, match="comparison failed"):
        host.write_host_evidence(args, {"outcome": "fail"})
    assert json.loads(path.read_text()) == {"outcome": "fail", "level": "local-host"}


@pytest.mark.parametrize("parity,true_streaming", [(False, False), (True, True)])
def test_agent_host_refuses_mislabelled_transport(
    agent: ModuleType, parity: bool, true_streaming: bool
) -> None:
    # Given options that cannot produce this buffered adoption evidence.
    host = importlib.import_module("certify_upstream_host")
    args = Namespace(
        example="official_langchain_agent", parity=parity, true_streaming=true_streaming
    )
    # When starting the lane, then rejection happens before tools or processes are accessed.
    with pytest.raises(ValueError, match="buffered streaming only"):
        host.run(args)
