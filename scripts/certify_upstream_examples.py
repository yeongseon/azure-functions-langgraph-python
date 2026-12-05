"""Offline upstream baselines and installed-adapter parity; no cloud or model calls."""

from __future__ import annotations

import argparse
from importlib.metadata import version
import importlib.util
import json
from pathlib import Path
import platform
import stat
import sys
from types import ModuleType
from typing import Any

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "example",
        choices=(
            "official_deep_agents",
            "official_langchain_agent",
            "official_langgraph_basic",
            "official_langgraph_conversation",
            "official_langgraph_calculator",
            "official_langgraph_functional",
            "official_langgraph_interrupt",
            "official_langgraph_interrupt_v3",
            "official_langgraph_streaming",
            "official_langgraph_parallel",
        ),
    )
    parser.add_argument("--parity", action="store_true")
    parser.add_argument("--evidence")
    cli_args = parser.parse_args()
    if cli_args.parity and cli_args.evidence is None:
        parser.error("--parity requires --evidence")
    if (
        cli_args.example in {"official_langchain_agent", "official_deep_agents"}
        and not cli_args.parity
    ):
        parser.error("adoption requires --parity")
    if not cli_args.parity and (
        cli_args.evidence is not None
        or cli_args.example not in {"official_langgraph_basic", "official_langgraph_conversation"}
    ):
        parser.error("this example and --evidence require --parity")
    if cli_args.parity and cli_args.example == "official_langgraph_conversation":
        parser.error("conversation has no parity probe; omit --parity and --evidence")
    if cli_args.evidence is not None:
        if (
            not cli_args.evidence
            or cli_args.evidence.startswith("-")
            or cli_args.evidence.endswith(("/", "/.", "/.."))
        ):
            parser.error("--evidence must name a file, not a flag or directory")
        cli_args.evidence = Path(cli_args.evidence)
        try:
            if not cli_args.evidence.parent.is_dir():
                parser.error("--evidence parent directory must exist")
            try:
                mode = cli_args.evidence.lstat().st_mode
            except FileNotFoundError:
                mode = stat.S_IFREG
            if not stat.S_ISREG(mode):
                parser.error("--evidence must name a regular file")
            cli_args.evidence = cli_args.evidence.resolve()
        except (OSError, ValueError, RuntimeError) as error:
            parser.error(f"invalid --evidence path: {error}")
    if cli_args.example in {"official_langchain_agent", "official_deep_agents"}:
        try:
            cli_args.evidence.unlink(missing_ok=True)
        except (OSError, ValueError) as error:
            parser.error(f"cannot invalidate --evidence: {error}")

import azure.functions as func
from langchain_core.load import dumpd
from langgraph.checkpoint.memory import InMemorySaver

from azure_functions_langgraph import LangGraphApp

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PACKAGE = ROOT / "src" / "azure_functions_langgraph"
BASELINES = Path(__file__).resolve().parent / "upstream_baselines"
CONVERSATION_SOURCE = (BASELINES / "conversation.py").read_text()


def load_file(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load Python certification module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def message_contents(output: dict[str, Any]) -> list[str]:
    return [
        message.get("kwargs", message.get("data", message))["content"]
        for message in output["messages"]
    ]


def baseline(example: str) -> ModuleType:
    directory = ROOT / "examples" / example
    if example == "official_langgraph_basic":
        return load_file(BASELINES / "basic.py", "_pristine_basic")
    load_file(directory / "model.py", "model")
    module = load_file(BASELINES / "conversation.py", "_pristine_conversation")
    setattr(module, "graph", getattr(module, "builder").compile(checkpointer=InMemorySaver()))
    return module


def run(example: str) -> dict[str, Any]:
    upstream = baseline(example)
    directory = ROOT / "examples" / example
    if example == "official_langgraph_basic":
        hosted = load_file(directory / "upstream_graph.py", "_hosted_basic").graph
        name = "official_basic"
        calls = [("a", "Hi")]
    else:
        load_file(directory / "model.py", "model")
        hosted = load_file(directory / "upstream_graph.py", "upstream_graph").builder.compile(
            checkpointer=InMemorySaver()
        )
        name = "official_conversation"
        calls = [("a", "Hi"), ("a", "Continue"), ("b", "Separate")]
    app = LangGraphApp()
    app.register(graph=hosted, name=name)
    handler = next(
        function.get_user_function()
        for function in app.function_app.get_functions()
        if function.get_function_name() == f"aflg_{name}_invoke"
    )
    results = []
    for thread, text in calls:
        payload = {
            "input": {"messages": [{"role": "human", "content": text}]},
            "config": {"configurable": {"thread_id": thread}},
        }
        expected = dumpd(upstream.graph.invoke(payload["input"], payload["config"]))
        response = handler(
            func.HttpRequest(
                method="POST",
                url="/invoke",
                headers={"Content-Type": "application/json"},
                body=json.dumps(payload).encode(),
            )
        )
        if response.status_code != 200:
            raise RuntimeError("registered handler invoke failed")
        output = json.loads(response.get_body())["output"]
        if message_contents(output) != message_contents(expected):
            raise RuntimeError("registered handler differs from upstream baseline")
        if (
            example == "official_langgraph_basic"
            and not output["extra_field"] == expected["extra_field"] == 10
        ):
            raise RuntimeError("registered handler differs from upstream extra_field")
        results.append(message_contents(output))
    expected_contents = (
        [["Hi", "Hello!"]]
        if example == "official_langgraph_basic"
        else [
            ["Hi", "observed 1 human turn(s)"],
            ["Hi", "observed 1 human turn(s)", "Continue", "observed 2 human turn(s)"],
            ["Separate", "observed 1 human turn(s)"],
        ]
    )
    if results != expected_contents:
        raise RuntimeError("baseline and handler contents differ from expected conversation")
    return {
        "python": platform.python_version(),
        "versions": {
            distribution: version(distribution)
            for distribution in (
                "azure-functions-langgraph",
                "azure-functions",
                "langgraph",
                "langchain-core",
                "langgraph-checkpoint",
            )
        },
        "baseline_and_handler_contents": results,
        "scope": "offline baseline and handler",
    }


def require_installed_adapter(module_path: Path) -> None:
    if module_path.resolve().is_relative_to(SOURCE_PACKAGE):
        raise RuntimeError("certification requires an installed adapter, not the source tree")


if __name__ == "__main__":
    import azure_functions_langgraph

    require_installed_adapter(Path(azure_functions_langgraph.__file__))
    if cli_args.parity:
        import logging

        from certify_parity import run as run_parity

        logging.disable(logging.CRITICAL)
        evidence = run_parity(cli_args.example)
        report = evidence.model_dump_json(indent=2)
        try:
            if cli_args.evidence.is_symlink():
                raise OSError("evidence file is a symlink; refusing to overwrite")
            cli_args.evidence.write_text(report + "\n")
        except (OSError, ValueError) as error:
            raise SystemExit(f"cannot write evidence: {error}") from error
        if (
            cli_args.example in {"official_langchain_agent", "official_deep_agents"}
            and evidence.outcome != "pass"
        ):
            raise SystemExit("adoption comparison failed")
    else:
        print(json.dumps(run(cli_args.example), indent=2))
