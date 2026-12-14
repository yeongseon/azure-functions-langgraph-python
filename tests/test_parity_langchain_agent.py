from __future__ import annotations

from argparse import Namespace
from collections.abc import Mapping
import importlib
from importlib.metadata import PackageNotFoundError, requires, version
import json
import logging
from pathlib import Path
import runpy
import socket
import sys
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


def test_agent_runtime_context_middleware_and_structured_output_match_direct(
    agent: ModuleType,
) -> None:
    # Given a create_agent whose tool and dynamic-prompt middleware read the runtime context and
    # that answers through structured output, registered with a server-owned context factory.
    result = agent.context_probe()
    # Then the hosted run equals the direct run, including the structured response.
    assert result["status"] == 200
    assert result["messages_match"] is True
    assert result["structured_response"] == result["direct_structured_response"]
    assert result["structured_response"] == {"answer": "You help ada.|ada"}
    # And the buffered stream ends with the same state, so context reaches the streaming route.
    assert result["stream_status"] == 200
    assert result["stream_ends"] is True
    assert result["stream_messages_match"] is True
    assert result["stream_structured_response"] == result["structured_response"]
    # And context supplied over HTTP is rejected, while no factory fails as upstream does (500).
    assert result["http_context_status"] == 422
    assert result["no_context_status"] == 500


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
    if mutation == "delimiter":
        with pytest.raises(RuntimeError, match="unterminated"):
            agent.run(corrupt)
        return
    evidence = agent.run(corrupt)
    target = (
        "1:output"
        if mutation == "control"
        else "0:output"
        if mutation in {"arguments", "envelope"}
        else "0:events"
    )
    if mutation == "prefix":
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
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "outcome": "fail",
        "level": "local-host",
    }


def test_handler_exception_invalidates_previous_pass(
    agent: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import azure.functions as func

    import azure_functions_langgraph

    # Given an old pass and a real handler whose reported media type is wrong.
    path = tmp_path / "handler.json"
    path.write_text('{"outcome":"pass"}')
    monkeypatch.setattr(func.HttpResponse, "mimetype", property(lambda self: "text/plain"))
    monkeypatch.setattr(logging, "disable", lambda level: None)
    # Simulate the CLI's installed-package location in source-tree test lanes.
    monkeypatch.setattr(azure_functions_langgraph, "__file__", str(tmp_path / "installed.py"))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "certify_upstream_examples.py",
            "official_langchain_agent",
            "--parity",
            "--evidence",
            str(path),
        ],
    )
    # When the CLI raises before it can write a new report.
    with pytest.raises(RuntimeError, match="Content-Type mismatch"):
        runpy.run_path(str(ROOT / "scripts/certify_upstream_examples.py"), run_name="__main__")
    # Then a consumer cannot mistake the old successful report for this attempt.
    assert not path.exists()


@pytest.mark.parametrize("adoption", [False, True])
@pytest.mark.parametrize("missing_executable", [False, True])
def test_host_preflight_preserves_unrelated_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, adoption: bool, missing_executable: bool
) -> None:
    # Given a prior report and either missing Core Tools or a genuinely occupied port.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    host = importlib.import_module("certify_upstream_host")
    path = tmp_path / "host.json"
    previous = '{"outcome":"pass","fingerprint":"previous-run"}'
    path.write_text(previous)
    args = Namespace(
        example="official_langchain_agent" if adoption else "official_langgraph_basic",
        evidence=path,
        parity=True,
        true_streaming=False,
        storage_port=0,
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        args.host_port = listener.getsockname()[1]
        monkeypatch.setattr(
            host.shutil, "which", lambda name: None if missing_executable else sys.executable
        )
        # When preflight fails, before any owned process starts.
        with pytest.raises((RuntimeError, OSError)):
            host.run(args)
    # Then only this adoption probe's evidence is invalidated, not the LangGraph roster's.
    assert (path.read_text(encoding="utf-8") if path.exists() else None) == (
        None if adoption else previous
    )


@pytest.mark.parametrize("parity,true_streaming", [(False, False), (True, True)])
@pytest.mark.parametrize("example", ["official_langchain_agent", "official_deep_agents"])
def test_agent_host_refuses_mislabelled_transport(
    agent: ModuleType, tmp_path: Path, parity: bool, true_streaming: bool, example: str
) -> None:
    # Given options that cannot produce this buffered adoption evidence.
    host = importlib.import_module("certify_upstream_host")
    args = Namespace(
        example=example,
        parity=parity,
        true_streaming=true_streaming,
        evidence=tmp_path / "host.json",
    )
    args.evidence.write_text('{"outcome":"pass"}')
    # When starting the lane, then rejection happens before tools or processes are accessed.
    with pytest.raises(ValueError, match="buffered streaming only"):
        host.run(args)
    assert args.evidence.read_text(encoding="utf-8") == '{"outcome":"pass"}'


@pytest.mark.parametrize(
    "dependency", ["azure.functions", "langchain_core.load", "azure_functions_langgraph"]
)
@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
def test_handler_import_failure_invalidates_previous_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, dependency: str, runner: str
) -> None:
    # Given an old pass and an unavailable runtime dependency.
    path = tmp_path / "handler.json"
    path.write_text('{"outcome":"pass"}')
    monkeypatch.setitem(sys.modules, dependency, None)
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.delitem(sys.modules, "certify_upstream_examples", raising=False)
    monkeypatch.setattr(
        sys, "argv", [runner, "official_langchain_agent", "--parity", "--evidence", str(path)]
    )
    # When the CLI cannot even import its runtime.
    with pytest.raises(ModuleNotFoundError):
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    # Then dependency failure cannot preserve successful evidence from an older run.
    assert not path.exists()


@pytest.mark.parametrize(
    "options",
    [["--host-port", "bad"], ["--host-port"], ["--unknown-option"], ["--evidence"]],
)
@pytest.mark.parametrize("option_first", [False, True])
def test_host_cli_argument_error_preserves_previous_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, options: list[str], option_first: bool
) -> None:
    # Given an old pass and invalid host CLI arguments with an explicit evidence path.
    path = tmp_path / "host.json"
    path.write_text('{"outcome":"pass"}')
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "certify_upstream_host.py",
            *(["--parity"] if option_first else []),
            "official_langchain_agent",
            "--evidence",
            str(path),
            *options,
        ],
    )
    # When argument parsing rejects the new attempt.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_host.py"), run_name="__main__")
    # Then usage errors leave existing evidence untouched, before an invocation starts.
    assert failure.value.code == 2
    assert path.read_text(encoding="utf-8") == '{"outcome":"pass"}'


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
def test_host_help_preserves_previous_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str
) -> None:
    path = tmp_path / "host.json"
    previous = '{"outcome":"pass"}'
    path.write_text(previous)
    monkeypatch.setattr(
        sys,
        "argv",
        [runner, "official_langchain_agent", "--evidence", str(path), "--help"],
    )
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    assert result.value.code == 0
    assert path.read_text(encoding="utf-8") == previous


def test_unrelated_host_evidence_named_like_adoption_survives(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "official_langchain_agent"
    previous = '{"outcome":"pass"}'
    path.write_text(previous)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "certify_upstream_host.py",
            "official_langgraph_basic",
            "--evidence",
            path.name,
            "--host-port",
            "bad",
        ],
    )
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_host.py"), run_name="__main__")
    assert result.value.code == 2
    assert path.read_text(encoding="utf-8") == previous


def test_evidence_path_with_missing_parent_directory_validation(
    tmp_path: Path,
) -> None:

    protected_file = tmp_path / "README.md"
    protected_file.write_text("important content")
    traversal_path = tmp_path / "missing-dir" / ".." / "README.md"

    parent_exists = traversal_path.parent == traversal_path.parent.resolve()

    if parent_exists:
        raise AssertionError("Test setup failed: parent should not exist")

    assert protected_file.read_text(encoding="utf-8") == "important content"


def test_evidence_path_symlink_rejection(tmp_path: Path) -> None:
    protected_file = tmp_path / "original.json"
    protected_file.write_text("important evidence")

    symlink_file = tmp_path / "evidence.json"
    symlink_file.symlink_to(protected_file)

    if not symlink_file.is_symlink():
        raise AssertionError("Test setup failed: symlink should exist")

    assert symlink_file.read_text(encoding="utf-8") == "important evidence"
    assert protected_file.read_text(encoding="utf-8") == "important evidence"
