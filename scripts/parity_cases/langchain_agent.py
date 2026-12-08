"""Optional no-context adoption probe; deliberately outside the seven-case aggregate."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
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
from langchain.agents import create_agent
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langchain.agents.structured_output import ToolStrategy
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    SystemMessage,
    ToolMessage,
    message_to_dict,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from parity_cases.offline import offline_execution
from parity_cases.streaming_updates import parse_sse
from parity_report import Observation, Record, compare, fingerprint
from pydantic import BaseModel, JsonValue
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


@dataclass
class Ctx:
    user_name: str


class Reply(BaseModel):
    answer: str


@tool
def whoami(runtime: ToolRuntime[Ctx]) -> str:
    """Return the current user name from the runtime context."""
    return runtime.context.user_name


@dynamic_prompt
def context_prompt(request: ModelRequest) -> str:
    return f"You help {request.runtime.context.user_name}."


class ContextModel(BaseChatModel):
    """Scripted tool loop: read the context in a tool, then answer through structured output."""

    @property
    def _llm_type(self) -> str:
        return "substituted-context-offline"

    def bind_tools(self, tools: object, **kwargs: object) -> ContextModel:
        return self

    def _generate(
        self, messages: list[object], stop: object = None, run_manager: object = None, **kw: object
    ) -> ChatResult:
        last = messages[-1]
        system = next((m.content for m in messages if isinstance(m, SystemMessage)), "")
        if isinstance(last, ToolMessage) and last.name == "whoami":
            call = {"name": "Reply", "args": {"answer": f"{system}|{last.content}"}}
            reply = AIMessage(content="", id="a2", tool_calls=[{**call, "id": "c2"}])
        elif isinstance(last, ToolMessage):
            reply = AIMessage(content="done", id="a3")
        else:
            call = {"name": "whoami", "args": {}}
            reply = AIMessage(content="", id="a1", tool_calls=[{**call, "id": "c1"}])
        return ChatResult(generations=[ChatGeneration(message=reply)])


def context_agent() -> LangGraphLike:
    return create_agent(
        ContextModel(),
        tools=[whoami],
        middleware=[context_prompt],
        context_schema=Ctx,
        response_format=ToolStrategy(Reply),
    )


def context_probe() -> dict[str, JsonValue]:
    """Supplemental handler diagnostic: a create_agent with context, middleware and structure.

    Not an additional official scenario, host claim or provider claim: the model is a scripted
    substitution. The tool and the dynamic-prompt middleware both read the server-owned context.
    """
    agent = context_agent()
    payload: dict[str, JsonValue] = {"messages": [{"role": "user", "content": "hi"}]}
    direct = agent.invoke(payload, context=Ctx("ada"))
    app = LangGraphApp()
    app.register(agent, "agent", context_factory=lambda authorization: Ctx("ada"))
    functions = {
        f.get_function_name(): f.get_user_function() for f in app.function_app.get_functions()
    }

    def post(name: str, body: dict[str, JsonValue]) -> func.HttpResponse:
        return functions[name](
            func.HttpRequest(method="POST", url="/x", body=json.dumps(body).encode())
        )

    hosted = post("aflg_agent_invoke", {"input": payload})
    streamed = post("aflg_agent_stream", {"input": payload})
    frames = streamed.get_body().decode().strip().split("\n\n")
    last = json.loads(frames[-2].split("data: ", 1)[1])
    rejected = post("aflg_agent_invoke", {"input": payload, "context": {"user_name": "mallory"}})
    bare = LangGraphApp()
    bare.register(agent, "agent")
    bare_fn = {
        f.get_function_name(): f.get_user_function() for f in bare.function_app.get_functions()
    }
    control = bare_fn["aflg_agent_invoke"](
        func.HttpRequest(method="POST", url="/x", body=json.dumps({"input": payload}).encode())
    )
    output = json.loads(hosted.get_body())["output"]
    expected = normalize(
        json.loads(json.dumps({"messages": direct["messages"]}, default=message_to_dict))
    )
    return {
        "status": hosted.status_code,
        "messages_match": normalize(output["messages"]) == expected["messages"],
        "structured_response": output.get("structured_response"),
        "direct_structured_response": direct["structured_response"].model_dump(),
        "stream_status": streamed.status_code,
        "stream_ends": frames[-1] == "event: end\ndata: {}",
        "stream_structured_response": last.get("structured_response"),
        "stream_messages_match": normalize(last["messages"]) == expected["messages"],
        "http_context_status": rejected.status_code,
        "no_context_status": control.status_code,
    }
