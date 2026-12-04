"""Optional no-context adoption probe; deliberately outside the seven-case aggregate."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Final, Literal
from unittest.mock import patch

import azure.functions as func
from certify_upstream_examples import BASELINES, ROOT, load_file
from langchain_core.messages import message_to_dict
from parity_cases.offline import offline_execution
from parity_cases.streaming_updates import parse_sse
from parity_report import Observation, Record, compare, fingerprint
from pydantic import JsonValue
from upstream_baselines.langchain_create_agent_model import WeatherModel

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.protocols import LangGraphLike

SOURCE: Final = BASELINES / "langchain_create_agent.txt"
SOURCE_SHA256: Final = "4d04f46439ad756548e1de1643cefed755541a6e71470b8db0d0ade49aa7c193"
Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]


class AgentEvidence(Record):
    case_id: Literal["langchain-create-agent"] = "langchain-create-agent"
    level: Literal["registered-handler", "local-host"]
    outcome: Literal["pass", "fail"]
    comparisons: dict[str, bool]
    fingerprints: dict[str, str]
    environment: dict[str, str]
    source_sha256: str = SOURCE_SHA256
    model: str = "WeatherModel deterministic substitution; original OpenAI provider unverified"
    backend: str = "none; unchanged upstream create_agent without checkpointer"
    not_applicable: tuple[str, ...] = (
        "structured output and middleware: absent from selected basic quickstart",
        "runtime context, multi-mode streams, stream resume: deferred to #1162/#1163/#1164",
        "original-provider execution and Azure: not authorized, not exercised",
    )
    diagnostics: dict[str, JsonValue]


def graph() -> LangGraphLike:
    """Retain the official construction; substitute only model initialization."""
    source = SOURCE.read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("LangChain upstream fixture changed; reverify pinned source")
    with patch("langchain.agents.factory.init_chat_model", return_value=WeatherModel()):
        with tempfile.TemporaryDirectory(prefix="langchain-baseline-") as temporary:
            path = Path(temporary) / "upstream.py"
            path.write_bytes(source.split(b"\nresult =")[0])
            module = load_file(path, "_official_langchain_agent")
    agent: LangGraphLike = module.agent
    return agent


def payloads() -> list[dict[str, JsonValue]]:
    return [
        {"input": {"messages": [{"role": "user", "content": text}]}, "config": {}}
        for text in ("What's the weather in San Francisco?", "Say hello.")
    ]


def normalize(value: JsonValue) -> JsonValue:
    # Minimum LangGraph generates bare UUID message ids; never normalize tool-call linkage.
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if isinstance(value, dict):
        result = {key: normalize(item) for key, item in value.items()}
        identifier = result.get("id")
        if (
            "content" in result
            and result.get("type") in {"human", "ai", "tool"}
            and isinstance(identifier, str)
            and re.fullmatch(r"(?:lc_)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identifier)
        ):
            result["id"] = "generated-message-id"
        return result
    return value


def native(agent: LangGraphLike) -> list[Observation]:
    results = []
    for payload in payloads():
        output = normalize(
            json.loads(
                json.dumps(agent.invoke(deepcopy(payload["input"]), {}), default=message_to_dict)
            )
        )
        events: list[JsonValue] = [
            {"event": "data", "data": normalize(json.loads(json.dumps(v, default=message_to_dict)))}
            for v in agent.stream(deepcopy(payload["input"]), {}, stream_mode="values")
        ]
        if not events or events[-1] != {"event": "data", "data": output}:
            raise RuntimeError("native values stream is empty or differs from invoke")
        events.append({"event": "end", "data": {}})
        results.append(Observation(output=output, error=None, events=events))
    weather = results[0].output
    control = results[1].output
    if not (
        isinstance(weather, dict)
        and isinstance(weather["messages"], list)
        and isinstance(control, dict)
        and isinstance(control["messages"], list)
    ):
        raise RuntimeError("native agent did not return messages")
    messages = weather["messages"]
    call, tool, answer = [message["data"] for message in messages[1:]]
    if not (isinstance(call, dict) and isinstance(tool, dict) and isinstance(answer, dict)):
        raise RuntimeError("native agent returned malformed messages")
    expected_calls: JsonValue = [
        {
            "name": "get_weather",
            "args": {"city": "San Francisco"},
            "id": "call-1",
            "type": "tool_call",
        }
    ]
    if (
        call["tool_calls"] != expected_calls
        or tool["tool_call_id"] != "call-1"
        or tool["content"] != "It's always sunny in San Francisco!"
        or answer["content"] != tool["content"]
        or len(control["messages"]) != 2
        or control["messages"][-1]["data"]["content"] != "Hello!"
    ):
        raise RuntimeError("native weather/tool/control fixture failed")
    return results


def handler_transport(agent: LangGraphLike | None = None) -> Transport:
    app = LangGraphApp()
    app.register(graph=agent or graph(), name="parity")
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
        expected = "text/event-stream" if operation == "stream" else "application/json"
        content_type = response.headers.get("Content-Type", response.mimetype or "")
        if content_type.split(";")[0] != expected:
            raise RuntimeError("LangChain handler response Content-Type mismatch")
        return response.status_code, response.get_body().decode()

    return call


def run(call: Transport | None = None) -> AgentEvidence:
    from certify_parity import environment

    with offline_execution():
        agent = graph()
        baseline = native(agent)
        transport = call or handler_transport(agent)
        hosted = []
        for payload in payloads():
            status, body = transport("invoke", payload)
            parsed = json.loads(body)
            stream_status, body = transport("stream", {**payload, "stream_mode": "values"})
            hosted.append(
                Observation(
                    output=normalize(parsed.get("output")),
                    error=None
                    if status == stream_status == 200
                    and set(parsed) == {"output"}
                    and body.replace("\r\n", "\n").endswith("\n\n")
                    and body.startswith("event: ")
                    else "HTTP response contract",
                    events=normalize(parse_sse(body)),
                )
            )
    comparisons = compare(baseline, hosted)
    return AgentEvidence(
        level="registered-handler",
        outcome="pass" if all(comparisons.values()) else "fail",
        comparisons=comparisons,
        fingerprints={
            "native": fingerprint([item.model_dump(mode="json") for item in baseline]),
            "hosted": fingerprint([item.model_dump(mode="json") for item in hosted]),
        },
        environment=environment(),
        diagnostics={
            "native": [item.model_dump(mode="json") for item in baseline],
            "hosted": [item.model_dump(mode="json") for item in hosted],
        },
    )


def stage(app: Path) -> None:
    shutil.copyfile(ROOT / "examples/official_langgraph_basic/host.json", app / "host.json")
    # Import the same pinned loader in the isolated worker, without adding src to sys.path.
    (app / "function_app.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
        "from parity_cases.langchain_agent import graph\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        "langgraph_app = LangGraphApp()\n"
        "langgraph_app.register(graph=graph(), name='official_langchain_agent')\n"
        "app = langgraph_app.function_app\n"
    )


def stage_host(app: Path, env: dict[str, str]) -> None:
    stage(app)
    for flag in (
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_TRACING",
        "LANGSMITH_TRACING_V2",
        "LANGCHAIN_HANDLER",
    ):
        env[flag] = "false"
