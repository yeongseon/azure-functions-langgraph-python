"""Optional substituted research quickstart, outside the LangGraph aggregate."""

from __future__ import annotations

import ast
from copy import deepcopy
from datetime import datetime
import hashlib
from importlib.metadata import distribution
import json
from pathlib import Path
import shutil
import tempfile
from types import ModuleType
from typing import Final, Literal
from unittest.mock import patch

from certify_upstream_examples import BASELINES, ROOT, load_file
from deepagents.backends import StateBackend
from langchain_core.messages import message_to_dict
from parity_cases.langchain_agent import Transport, handler_transport
from parity_cases.langchain_agent import normalize as normalize_messages
from parity_cases.offline import offline_execution
from parity_cases.streaming_updates import parse_sse
from parity_report import Observation, Record, compare, fingerprint
from pydantic import JsonValue
from upstream_baselines.deep_agents_model import FACT, FILE, OfflineSearch, ResearchModel

import azure_functions_langgraph
from azure_functions_langgraph.protocols import LangGraphLike

SOURCE: Final = BASELINES / "deep_agents.txt"
SOURCE_SHA256: Final = "9e90d2de72f1e65b6f2bad12d4ed4362e2adc45dfba648eed44608a82061bd5b"


class DeepEvidence(Record):
    case_id: Literal["deep-agents-quickstart"] = "deep-agents-quickstart"
    level: Literal["registered-handler", "local-host"]
    outcome: Literal["pass", "fail"]
    comparisons: dict[str, bool]
    fingerprints: dict[str, str]
    environment: dict[str, str]
    source_sha256: str = SOURCE_SHA256
    harness_sha256: str
    installed_wheel_record_sha256: str
    model: str = "ResearchModel and OfflineSearch substitutions; original providers unverified"
    backend: str = "explicit StateBackend; within-run graph state only, no checkpointer or shell"
    not_applicable: tuple[str, ...] = (
        "subagents/task namespaces, planning, skills, summarization: not exercised",
        "runtime context, multi stream modes, stream resume: not exercised",
        "original-provider execution, Azure, persistence/restart: not exercised",
    )
    diagnostics: dict[str, JsonValue]


def graph() -> LangGraphLike:
    source = SOURCE.read_bytes()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("Deep Agents upstream fixture changed; reverify pinned source")
    # Preserve upstream AST except the declared fake model and safe backend keywords.
    tree = ast.parse(source.split(b"\nresult =")[0])
    assignment = tree.body[-1]
    if not isinstance(assignment, ast.Assign) or not isinstance(assignment.value, ast.Call):
        raise RuntimeError("unexpected upstream construction")
    assignment.value.keywords.append(
        ast.keyword(arg="backend", value=ast.Name(id="offline_backend", ctx=ast.Load()))
    )
    for keyword in assignment.value.keywords:
        if keyword.arg == "model":
            keyword.value = ast.Name(id="offline_model", ctx=ast.Load())
    ast.fix_missing_locations(tree)
    tavily = ModuleType("tavily")
    tavily.TavilyClient = OfflineSearch

    with (
        patch.dict("sys.modules", {"tavily": tavily}),
        patch.dict("os.environ", {"TAVILY_API_KEY": "offline-placeholder"}),
    ):
        with tempfile.TemporaryDirectory(prefix="deep-agents-baseline-") as temporary:
            path = Path(temporary) / "upstream.py"
            # Supply the backend through a temporary import, not an upstream graph rewrite.
            wiring = ModuleType("_deep_agents_backend")
            wiring.backend = StateBackend()
            wiring.model = ResearchModel()
            path.write_text(
                "from _deep_agents_backend import backend as offline_backend\n"
                "from _deep_agents_backend import model as offline_model\n" + ast.unparse(tree)
            )
            with patch.dict("sys.modules", {"_deep_agents_backend": wiring}):
                compiled: LangGraphLike = load_file(path, "_official_deep_agents").agent
    return compiled


def payloads() -> list[dict[str, JsonValue]]:
    return [
        {"input": {"messages": [{"role": "user", "content": "What is langgraph?"}]}, "config": {}}
    ]


def _validate_utc_offset_syntax(timestamp: str) -> None:
    """Validate UTC offset syntax strictly: Z or ±HH:MM with hours 00-23, minutes 00-59."""
    # Must end with Z or ±HH:MM pattern
    if timestamp.endswith("Z"):
        return
    # Check for ±HH:MM at the end: must have a colon at the right position (len >= 6)
    # and the sign must be at position -6, colon at position -3
    if len(timestamp) >= 6 and timestamp[-6] in {"+", "-"} and timestamp[-3] == ":":
        try:
            offset_str = timestamp[-5:]  # HH:MM
            hours_str, minutes_str = offset_str.split(":")
            hours = int(hours_str)
            minutes = int(minutes_str)
            if not (0 <= hours <= 23):
                raise ValueError(f"offset hours out of range: {hours}")
            if not (0 <= minutes <= 59):
                raise ValueError(f"offset minutes out of range: {minutes}")
            return
        except (ValueError, IndexError) as e:
            raise ValueError(f"invalid UTC offset syntax: {e}") from e
    # Check if it looks like it was trying to be an offset (has ±) but is malformed
    # (e.g., one-digit hour like +0:00 or -5:00)
    if len(timestamp) > 0 and timestamp[-1:] in {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9"}:
        # Look for a + or - sign that might indicate a malformed offset attempt
        for i in range(len(timestamp) - 1, max(0, len(timestamp) - 8), -1):
            if timestamp[i] in {"+", "-"}:
                # Found a potential malformed offset
                potential_offset = timestamp[i:]
                if ":" in potential_offset:
                    # Has a colon, so it looks like a malformed ±H:MM or ±HH:M case
                    raise ValueError(
                        f"invalid UTC offset syntax: malformed offset '{potential_offset}'"
                    )
    raise ValueError("timestamp must end with Z or ±HH:MM")


def normalize(value: JsonValue) -> JsonValue:
    value = normalize_messages(value)
    if isinstance(value, dict):
        files = value.get("files")
        if isinstance(files, dict):
            for data in files.values():
                if isinstance(data, dict):
                    for field in ("created_at", "modified_at"):
                        if field in data:
                            timestamp = data[field]
                            if not isinstance(timestamp, str):
                                raise ValueError(
                                    f"{field} must be a timezone-bearing datetime string"
                                )
                            # Validate offset syntax: catches timezone-bearing strings with bad
                            # offsets and distinguishes them from strings missing timezone entirely.
                            try:
                                _validate_utc_offset_syntax(timestamp)
                            except ValueError as e:
                                error_msg = str(e)
                                if "must end with Z or ±HH:MM" in error_msg:
                                    raise ValueError(
                                        f"{field} must be a timezone-bearing datetime string"
                                    ) from e
                                raise ValueError(
                                    f"{field} has invalid UTC offset syntax: {e}"
                                ) from e
                            # Try to parse; catch truly malformed strings
                            try:
                                dt = datetime.fromisoformat(timestamp)
                            except ValueError as e:
                                raise ValueError(
                                    f"{field} must be a timezone-bearing datetime string"
                                ) from e
                            if dt.utcoffset() is None:
                                raise ValueError(
                                    f"{field} must be a timezone-bearing datetime string"
                                )
                            data[field] = "generated-file-time"
        return {key: normalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize(item) for item in value]
    return value


def native(agent: LangGraphLike) -> list[Observation]:
    payload = payloads()[0]
    output = normalize(
        json.loads(
            json.dumps(agent.invoke(deepcopy(payload["input"]), {}), default=message_to_dict)
        )
    )
    events: list[JsonValue] = [
        {"event": "data", "data": normalize(json.loads(json.dumps(value, default=message_to_dict)))}
        for value in agent.stream(deepcopy(payload["input"]), {}, stream_mode="values")
    ]
    if not events or events[-1] != {"event": "data", "data": output}:
        raise RuntimeError("native values stream is empty or differs from invoke")
    states = [event["data"] for event in events]
    if (
        [len(state["messages"]) for state in states] != list(range(1, 9))
        or any(state.get("files") for state in states[:4])
        or any(state["files"][FILE]["content"] != FACT for state in states[4:])
    ):
        raise RuntimeError("native values stream lost research transitions")
    messages = output["messages"]
    calls = [message["data"] for message in messages if message["type"] == "ai"]
    tools = [message["data"] for message in messages if message["type"] == "tool"]
    if (
        len(messages) != 8
        or [call["tool_calls"][0]["name"] for call in calls[:-1]]
        != ["internet_search", "write_file", "read_file"]
        or [tool["tool_call_id"] for tool in tools] != ["search-call", "write-call", "read-call"]
        or [call["tool_calls"][0]["args"] for call in calls[:-1]]
        != [
            {"query": "What is langgraph?"},
            {"file_path": FILE, "content": FACT},
            {"file_path": FILE},
        ]
        or any(tool["status"] != "success" for tool in tools)
        or tools[0]["content"] != FACT
        or tools[1]["content"] != f"Updated file {FILE}"
        or tools[2]["content"] != "@@ lines 1-1 of 1 @@\n" + FACT
        or calls[-1]["content"] != tools[2]["content"]
        or output["files"][FILE]["content"] != FACT
    ):
        raise RuntimeError("native search/write/read fixture failed")
    events.append({"event": "end", "data": {}})
    return [Observation(output=output, error=None, events=events)]


def run(call: Transport | None = None) -> DeepEvidence:
    from certify_parity import environment

    expected_package = distribution("azure-functions-langgraph").locate_file(
        "azure_functions_langgraph/__init__.py"
    )
    if Path(azure_functions_langgraph.__file__).resolve() != Path(expected_package).resolve():
        raise RuntimeError("Deep Agents evidence requires the distribution's imported adapter")
    with offline_execution():
        agent = graph()
        baseline = native(agent)
        transport = call or handler_transport(agent)
        payload = payloads()[0]
        status, body = transport("invoke", payload)
        parsed = json.loads(body)
        stream_status, body = transport("stream", {**payload, "stream_mode": "values"})
        hosted = [
            Observation(
                output=normalize(parsed.get("output")),
                error=None
                if status == stream_status == 200
                and set(parsed) == {"output"}
                and body.startswith("event: ")
                and body.replace("\r\n", "\n").endswith("\n\n")
                else "HTTP response contract",
                events=normalize(parse_sse(body)),
            )
        ]
    comparisons = compare(baseline, hosted)
    return DeepEvidence(
        level="registered-handler",
        outcome="pass" if all(comparisons.values()) else "fail",
        comparisons=comparisons,
        fingerprints={
            "native": fingerprint([item.model_dump(mode="json") for item in baseline]),
            "hosted": fingerprint([item.model_dump(mode="json") for item in hosted]),
        },
        harness_sha256=hashlib.sha256(
            Path(__file__).read_bytes() + (BASELINES / "deep_agents_model.py").read_bytes()
        ).hexdigest(),
        installed_wheel_record_sha256=hashlib.sha256(
            distribution("azure-functions-langgraph").read_text("RECORD").encode()
        ).hexdigest(),
        environment=environment(),
        diagnostics={
            "native": [item.model_dump(mode="json") for item in baseline],
            "hosted": [item.model_dump(mode="json") for item in hosted],
        },
    )


def stage_host(app: Path, env: dict[str, str]) -> None:
    shutil.copyfile(ROOT / "examples/official_langgraph_basic/host.json", app / "host.json")
    (app / "function_app.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
        "from parity_cases.deep_agents import graph\n"
        "from parity_cases.offline import offline_execution\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        "langgraph_app = LangGraphApp()\n"
        "with offline_execution():\n"
        "    langgraph_app.register(graph=graph(), name='official_deep_agents')\n"
        "app = langgraph_app.function_app\n"
        "import hashlib\n"
        "from importlib.metadata import distribution\n"
        "import azure.functions as func\n"
        "@app.route(route='parity-wheel-record', auth_level=func.AuthLevel.FUNCTION)\n"
        "def parity_wheel_record(req: func.HttpRequest) -> func.HttpResponse:\n"
        "    import azure_functions_langgraph\n"
        "    from pathlib import Path\n"
        "    dist = distribution('azure-functions-langgraph')\n"
        "    expected = Path(dist.locate_file('azure_functions_langgraph/__init__.py')).resolve()\n"
        "    if Path(azure_functions_langgraph.__file__).resolve() != expected:\n"
        "        return func.HttpResponse('adapter import mismatch', status_code=500)\n"
        "    record = distribution('azure-functions-langgraph').read_text('RECORD')\n"
        "    return func.HttpResponse(hashlib.sha256(record.encode()).hexdigest())\n"
    )
    for flag in (
        "LANGSMITH_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_TRACING",
        "LANGSMITH_TRACING_V2",
        "LANGCHAIN_HANDLER",
    ):
        env[flag] = "false"
