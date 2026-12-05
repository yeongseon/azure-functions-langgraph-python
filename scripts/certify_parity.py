"""Shared native/handler/host probes; deterministic fixtures only, no provider calls."""

# allow: SIZE_OK - basic/calculator source identity and execution comparison form one baseline.

from __future__ import annotations

import ast
from collections.abc import Callable
from copy import deepcopy
from difflib import unified_diff
import hashlib
import importlib
from importlib.metadata import distributions
import json
from pathlib import Path
import platform
import tempfile
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch

import azure.functions as func
from certify_upstream_examples import BASELINES, ROOT, load_file
from langchain_core.messages import message_to_dict
from message_comparison import normalize_message_ids
from parity_report import Evidence, Observation, compare, fingerprint
from pydantic import JsonValue
from upstream_baselines.calculator_model import CalculatorModel

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.protocols import LangGraphLike

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]
INTERRUPT_EXAMPLES = ("official_langgraph_interrupt", "official_langgraph_interrupt_v3")

if TYPE_CHECKING:
    from parity_cases.deep_agents import DeepEvidence
    from parity_cases.langchain_agent import AgentEvidence


def environment() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        **{dist.metadata["Name"]: dist.version for dist in distributions()},
    }


def calculator_import_blocker() -> str | None:
    try:
        importlib.import_module("langchain.tools")
    except ImportError as error:
        if error.name != "langgraph.runtime" or not str(error).startswith(
            "cannot import name 'ExecutionInfo' from 'langgraph.runtime'"
        ):
            raise
        return (
            "blocked: calculator's langchain.tools import requires ExecutionInfo from "
            "langgraph.runtime; installed LangChain/LangGraph/prebuilt dependencies "
            "are incompatible"
        )
    return None


def normalize(value: JsonValue) -> JsonValue:
    """Unwrap messages and canonicalize auto ids; retain explicit ids and state fields."""
    value = normalize_message_ids(value)
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if isinstance(value, dict):
        if (
            set(value) == {"type", "data"}
            and isinstance(value["data"], dict)
            and value["type"] == value["data"].get("type")
            and "content" in value["data"]
        ):
            return normalize(value["data"])
        return {key: normalize(item) for key, item in value.items()}
    return value


def source_info(example: str) -> tuple[str, str]:
    basic = example == "official_langgraph_basic"
    source = BASELINES / ("basic.py" if basic else "calculator-original.txt")
    hosted = (
        ROOT / "examples" / example / "upstream_graph.py"
        if basic
        else BASELINES / "calculator-hosted.txt"
    )
    original, actual = source.read_text(), hosted.read_text()

    def graph_ast(text: str) -> list[str]:
        nodes = ast.parse(text).body
        imports = sorted(
            f"{getattr(node, 'module', '')}:{alias.name}:{alias.asname}"
            for node in nodes
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        )
        return imports + [
            ast.dump(node)
            for node in nodes
            if not isinstance(node, (ast.Import, ast.ImportFrom))
            and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
        ]

    if graph_ast(original.split("# Step 8:")[0]) != graph_ast(actual):
        raise RuntimeError("undocumented upstream graph logic change")
    return "".join(
        unified_diff(
            original.splitlines(True),
            actual.splitlines(True),
            fromfile=source.name,
            tofile="hosted.py",
        )
    ), hashlib.sha256(original.encode()).hexdigest()


def graph(example: str, native: bool) -> LangGraphLike:
    if example == "official_langgraph_basic":
        path = (
            BASELINES / "basic.py" if native else ROOT / "examples" / example / "upstream_graph.py"
        )
        return load_file(path, "_parity_basic").graph
    with patch("langchain.chat_models.init_chat_model", return_value=CalculatorModel()):
        with tempfile.TemporaryDirectory(prefix="calculator-baseline-") as temporary:
            source = Path(temporary) / "calculator.py"
            fixture = "calculator-original.txt" if native else "calculator-hosted.txt"
            source.write_text((BASELINES / fixture).read_text().split("# Step 8:")[0])
            return load_file(source, "_parity_calculator").agent


def payloads(example: str) -> list[dict[str, JsonValue]]:
    if example == "official_langgraph_parallel":
        from parity_cases.parallel_send import payload

        return [payload()]
    if example == "official_deep_agents":
        from parity_cases.deep_agents import payloads as deep_payloads

        return deep_payloads()
    if example == "official_langchain_agent":
        from parity_cases.langchain_agent import payloads as agent_payloads

        return agent_payloads()
    if example == "official_langgraph_streaming":
        from parity_cases.streaming_updates import payloads as streaming_payloads

        return streaming_payloads()
    if example == "official_langgraph_functional":
        from parity_cases.functional_task import payloads as functional_payloads

        return functional_payloads()
    if example in INTERRUPT_EXAMPLES:
        from parity_cases.interrupt_resume import payloads as interrupt_payloads

        return interrupt_payloads()
    inputs: list[JsonValue] = (
        [{"messages": [{"role": "human", "content": "Hi"}]}, {"extra_field": 0}]
        if example == "official_langgraph_basic"
        else [
            {"messages": [{"role": "human", "content": text}]}
            for text in ("Add 3 and 4.", "Divide 3 by 0.")
        ]
    )
    return [{"input": value, "config": {}} for value in inputs]


def native_observations(example: str) -> list[Observation]:
    results = []
    for payload in payloads(example):
        output, error = None, None
        events: list[JsonValue] = []
        try:
            output = normalize(
                json.loads(
                    json.dumps(
                        graph(example, True).invoke(deepcopy(payload["input"]), payload["config"]),
                        default=message_to_dict,
                    )
                )
            )
        except (KeyError, ZeroDivisionError):
            error = "graph execution failed"
        try:
            for state in graph(example, True).stream(
                deepcopy(payload["input"]), payload["config"], stream_mode="values"
            ):
                events.append(
                    {
                        "event": "data",
                        "data": normalize(json.loads(json.dumps(state, default=message_to_dict))),
                    }
                )
        except (KeyError, ZeroDivisionError):
            events.append({"event": "error", "data": {"error": "stream processing failed"}})
        events.append({"event": "end", "data": {}})
        results.append(Observation(output=output, error=error, events=events))
    if results[0].error or results[1].error != "graph execution failed":
        raise RuntimeError("native success/error fixture did not exercise its contract")
    return results


def handler_transport(example: str) -> Transport:
    app = LangGraphApp()
    app.register(graph=graph(example, False), name="parity")
    handlers = {
        function.get_function_name(): function.get_user_function()
        for function in app.function_app.get_functions()
    }

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        response = handlers[f"aflg_parity_{operation}"](
            func.HttpRequest(
                method="POST",
                url=f"/{operation}",
                headers={"Content-Type": "application/json"},
                body=json.dumps(payload).encode(),
            )
        )
        return response.status_code, response.get_body().decode()

    return call


def hosted_observations(example: str, call: Transport) -> list[Observation]:
    results = []
    for payload in payloads(example):
        status, body = call("invoke", payload)
        parsed = json.loads(body)
        output, error = None, None
        if status == 200 and set(parsed) == {"output"}:
            output = normalize(parsed["output"])
        elif (
            status == 500
            and parsed.get("error") == "error"
            and parsed.get("detail") == "Graph execution failed"
        ):
            error = "graph execution failed"
        else:
            raise RuntimeError("unexpected invoke response contract")
        status, body = call("stream", {**payload, "stream_mode": "values"})
        if status != 200:
            raise RuntimeError("unexpected stream HTTP status")
        events = []
        for frame in body.strip().split("\n\n"):
            event, data = frame.splitlines()
            value = json.loads(data.removeprefix("data: "))
            if event == "event: error":
                value.pop("request_id", None)
            events.append({"event": event.removeprefix("event: "), "data": normalize(value)})
        results.append(Observation(output=output, error=error, events=events))
    return results


def run(example: str, call: Transport | None = None) -> Evidence | AgentEvidence | DeepEvidence:
    if example == "official_langgraph_parallel":
        from parity_cases.parallel_send import run as run_parallel

        return run_parallel(call)
    if example == "official_deep_agents":
        from parity_cases.deep_agents import run as run_deep

        return run_deep(call)
    if example == "official_langchain_agent":
        from parity_cases.langchain_agent import run as run_agent

        return run_agent(call)
    if example == "official_langgraph_functional":
        from parity_cases.functional_task import run as run_functional

        return run_functional(call)
    if example in INTERRUPT_EXAMPLES:
        from parity_cases import interrupt_resume

        return (interrupt_resume.run_v3 if example.endswith("_v3") else interrupt_resume.run)(call)
    if example == "official_langgraph_streaming":
        from parity_cases.streaming_updates import run as streaming_run

        return streaming_run(call)
    diff, source_hash = source_info(example)
    blocker = calculator_import_blocker() if example == "official_langgraph_calculator" else None
    native = [] if blocker else native_observations(example)
    hosted = [] if blocker else hosted_observations(example, call or handler_transport(example))
    comparisons = compare(native, hosted)
    case_id: Literal["basic-stategraph", "calculator-tools"] = (
        "basic-stategraph" if example == "official_langgraph_basic" else "calculator-tools"
    )
    diagnostics: dict[str, JsonValue] = {}
    if case_id == "basic-stategraph" and call is None:
        from parity_cases.runtime_context import run as context_diagnostic

        diagnostics["runtime_context"] = context_diagnostic()
    return Evidence(
        case_id=case_id,
        level="local-host" if call else "registered-handler",
        outcome="blocked" if blocker else "pass" if all(comparisons.values()) else "fail",
        blocked_reason=blocker,
        comparisons=comparisons,
        fingerprints={
            "native": fingerprint([r.model_dump(mode="json") for r in native]),
            "hosted": fingerprint([r.model_dump(mode="json") for r in hosted]),
        },
        environment=environment(),
        source_diff=diff,
        source_sha256=source_hash,
        model="none"
        if case_id == "basic-stategraph"
        else "CalculatorModel fake; no original-provider parity",
        inputs=payloads(example),
        diagnostics=diagnostics,
    )


def stage_calculator(app: Path) -> None:
    import shutil

    shutil.copyfile(BASELINES / "calculator-hosted.txt", app / "calculator.py")
    for name in ("calculator_model.py", "calculator.LICENSE"):
        shutil.copyfile(BASELINES / name, app / name)
    shutil.copyfile(ROOT / "examples/official_langgraph_basic/host.json", app / "host.json")
    (app / "function_app.py").write_text(
        "from unittest.mock import patch\n"
        "from calculator_model import CalculatorModel\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        "with patch('langchain.chat_models.init_chat_model', return_value=CalculatorModel()):\n"
        "    from calculator import agent\n"
        "langgraph_app = LangGraphApp()\n"
        "langgraph_app.register(graph=agent, name='official_calculator')\n"
        "app = langgraph_app.function_app\n"
    )


def stage_environment_probe(app: Path) -> None:
    with (app / "function_app.py").open("a") as source:
        source.write(
            "\nimport azure.functions as func\nimport azure_functions_langgraph\n"
            "import json, platform\nfrom importlib.metadata import distributions\n"
            "@app.route(route='parity-environment', auth_level=func.AuthLevel.FUNCTION)\n"
            "def parity_environment(req: func.HttpRequest) -> func.HttpResponse:\n"
            "    versions = {d.metadata['Name']: d.version for d in distributions()}\n"
            "    versions['python'] = platform.python_version()\n"
            "    versions['adapter_installed'] = "
            "'site-packages' in azure_functions_langgraph.__file__\n"
            "    return func.HttpResponse(json.dumps(versions), mimetype='application/json')\n"
        )
