"""Official updates/v2 parity, without invoke or a provider/model substitution."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Final

import anyio
import azure.functions as func
from certify_upstream_examples import BASELINES, load_file
from parity_report import Evidence, Observation, compare, fingerprint
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.protocols import LangGraphLike

EXAMPLE: Final = "official_langgraph_streaming"
SOURCE: Final = BASELINES / "streaming_updates.txt"
Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]


def graph() -> LangGraphLike:
    with tempfile.TemporaryDirectory(prefix="streaming-baseline-") as temporary:
        path = Path(temporary) / "upstream.py"
        path.write_text(SOURCE.read_text())
        result: LangGraphLike = load_file(path, "_official_streaming_updates").graph
    return result


def payloads() -> list[dict[str, JsonValue]]:
    inputs: list[JsonValue] = [{"topic": "ice cream"}, {"topic": 7}]
    return [
        {
            "input": value,
            "stream_mode": "updates",
            "version": "v2",
            "config": {},
        }
        for value in inputs
    ]


def stream_v2_probe() -> list[JsonValue]:
    return json.loads(
        json.dumps(
            list(graph().stream({"topic": "ice cream"}, stream_mode="updates", version="v2"))
        )
    )


def stream_v2_blocker() -> str | None:
    """Probe emitted v2 envelopes; older graphs may silently accept version in kwargs."""
    if stream_v2_probe() != [
        {"type": "updates", "ns": [], "data": {"refine_topic": {"topic": "ice cream and cats"}}},
        {
            "type": "updates",
            "ns": [],
            "data": {"generate_joke": {"joke": "This is a joke about ice cream and cats"}},
        },
    ]:
        return "blocked: installed LangGraph lacks stream version=v2 envelopes (type/ns/data)"
    return None


def parse_sse(body: str) -> list[JsonValue]:
    """Strictly parse our finite SSE contract; only correlation IDs are discarded."""
    events: list[JsonValue] = []
    frames = body.replace("\r\n", "\n").split("\n\n")
    if frames[-1]:
        raise RuntimeError("unterminated SSE frame")
    for frame in frames[:-1]:
        event_line, data_line = frame.splitlines()
        if not data_line.startswith("data: "):
            raise RuntimeError("malformed SSE frame")
        name = event_line.removeprefix("event: ") if event_line.startswith("event: ") else "message"
        data = json.loads(data_line.removeprefix("data: "))
        if name == "error" and not isinstance(data.pop("request_id", None), str):
            raise RuntimeError("missing error correlation id")
        events.append({"event": name, "data": data})
    return events


def native() -> list[Observation]:
    results = []
    for payload in payloads():
        events: list[JsonValue] = []
        error = None
        try:
            stream = getattr(graph(), "stream")
            for part in stream(
                payload["input"], payload["config"], stream_mode="updates", version="v2"
            ):
                events.append({"event": "data", "data": json.loads(json.dumps(part))})
        except TypeError:
            error = "TypeError"
            events.append({"event": "error", "data": {"error": "stream processing failed"}})
        # Native exhaustion/exception is mapped to the adapter's documented framing,
        # not falsely described as native LangGraph emitting SSE error/end events.
        events.append({"event": "end", "data": {}})
        results.append(Observation(output=None, error=error, events=events))
    if len(results[0].events) != 3 or results[1].error != "TypeError":
        raise RuntimeError("native fixtures did not exercise updates and failure")
    return results


def hosted(call: Transport) -> list[Observation]:
    results = []
    for payload in payloads():
        status, body = call("stream", payload)
        if status != 200:
            raise RuntimeError("expected SSE HTTP 200")
        events = parse_sse(body)
        failed = any(isinstance(event, dict) and event["event"] == "error" for event in events)
        results.append(
            Observation(output=None, error="TypeError" if failed else None, events=events)
        )
    return results


def buffered_transport(*, async_mode: bool = False, bound: bool = False) -> Transport:
    from parity_cases.streaming_modes import graph as modes_graph

    app = LangGraphApp()
    app.register(graph=graph(), name="parity", async_mode=async_mode)
    modes = modes_graph()
    app.register(
        graph=getattr(modes, "bind")(subgraphs=True) if bound else modes,
        name="modes",
        async_mode=async_mode,
    )
    handlers = {
        f.get_function_name(): f.get_user_function() for f in app.function_app.get_functions()
    }

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation not in {"stream", "stream-modes"}:
            raise RuntimeError("streaming parity must not invoke")
        handler = handlers[
            "aflg_modes_stream" if operation == "stream-modes" else "aflg_parity_stream"
        ]
        request = func.HttpRequest(
            method="POST",
            url="/stream",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload).encode(),
        )
        response = anyio.run(handler, request) if async_mode else handler(request)
        return response.status_code, response.get_body().decode()

    return call


class Request:
    def __init__(self, payload: dict[str, JsonValue]) -> None:
        self.payload = payload

    async def body(self) -> bytes:
        return json.dumps(self.payload).encode()


def true_transport(*, async_mode: bool = False, bound: bool = False) -> Transport:
    from parity_cases.streaming_modes import graph as modes_graph

    from azure_functions_langgraph.streaming import StreamingLangGraphApp

    app = StreamingLangGraphApp()
    app.register(graph=graph(), name="parity", async_mode=async_mode)
    modes = modes_graph()
    app.register(
        graph=getattr(modes, "bind")(subgraphs=True) if bound else modes,
        name="modes",
        async_mode=async_mode,
    )
    handlers = {
        f.get_function_name(): f.get_user_function() for f in app.function_app.get_functions()
    }

    async def collect(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        handler = handlers[
            "aflg_modes_stream" if operation == "stream-modes" else "aflg_parity_stream"
        ]
        response = await handler(Request(payload))
        if response.status_code != 200:
            return response.status_code, response.body.decode()
        chunks = [chunk async for chunk in response.body_iterator]
        return response.status_code, "".join(
            chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks
        )

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation not in {"stream", "stream-modes"}:
            raise RuntimeError("streaming parity must not invoke")
        return anyio.run(collect, operation, payload)

    return call


def run(call: Transport | None = None) -> Evidence:
    from certify_parity import environment
    from parity_cases.streaming_modes import mode_checks, v3_capability

    blocker = stream_v2_blocker()
    supports_v2 = blocker is None
    native_trace = native() if supports_v2 else []
    buffered = hosted(call or buffered_transport()) if supports_v2 else []
    comparisons = compare(native_trace, buffered)
    v2_rejection: dict[str, JsonValue] = {}
    if blocker:
        status, _ = (call or buffered_transport())("stream", payloads()[0])
        v2_rejection["hosted" if call else "buffered"] = status == 422
        if call is None:
            status, _ = true_transport()("stream", payloads()[0])
            v2_rejection["true"] = status == 422
    supplemental: dict[str, JsonValue] = {}
    candidate = os.environ.get("AFLG_PARITY_LANE", "candidate") == "candidate"
    if candidate:
        v3_status, _ = (call or buffered_transport())("stream", {**payloads()[0], "version": "v3"})
        supplemental = {
            "multi_mode_events": dict(mode_checks(call or buffered_transport())),
            "unsupported_v3_rejected": v3_status == 422,
        }
        if blocker:
            supplemental["unsupported_v2_rejected"] = v2_rejection["hosted" if call else "buffered"]
        if call is None:
            supplemental["multi_mode_true_events"] = dict(mode_checks(true_transport()))
            status, _ = true_transport()("stream", {**payloads()[0], "version": "v3"})
            supplemental["unsupported_v3_true_rejected"] = status == 422
            if blocker:
                supplemental["unsupported_v2_true_rejected"] = v2_rejection["true"]
    supplemental_pass = all(
        bool(value) and all(item is True for item in value.values())
        if isinstance(value, dict)
        else value is True
        for value in supplemental.values()
    )
    if supports_v2:
        status, _ = (call or buffered_transport())("stream", {**payloads()[0], "version": "v3"})
        comparisons["unsupported_v3_rejected"] = status == 422
        if call is None:
            status, _ = true_transport()("stream", {**payloads()[0], "version": "v3"})
            comparisons["unsupported_v3_true_rejected"] = status == 422
            comparisons["true_events"] = all(
                compare(native_trace, hosted(true_transport())).values()
            )
    return Evidence(
        case_id="streaming-updates",
        level="local-host" if call else "registered-handler",
        outcome="fail"
        if not supplemental_pass or not all(v2_rejection.values())
        else "blocked"
        if not supports_v2
        else "pass"
        if all(comparisons.values())
        else "fail",
        blocked_reason=blocker,
        comparisons=comparisons,
        fingerprints={
            "native": fingerprint([r.model_dump(mode="json") for r in native_trace]),
            "hosted": fingerprint([r.model_dump(mode="json") for r in buffered]),
        },
        environment={**environment(), "artifact_lane": "candidate" if candidate else "published"},
        source_diff="",
        source_sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        model="none; original deterministic nodes, no substitution",
        inputs=payloads(),
        diagnostics={
            "supplemental_fake_model": supplemental,
            "event_stream_v3": v3_capability(),
            **(
                {"stream_v2_probe": stream_v2_probe(), "http_v2_rejection": v2_rejection}
                if blocker
                else {}
            ),
        },
    )


def stage(app: Path, true_streaming: bool) -> None:
    import shutil

    from certify_parity import ROOT

    shutil.copyfile(SOURCE, app / "upstream_graph.py")
    shutil.copyfile(Path(__file__).with_name("streaming_modes.py"), app / "streaming_modes.py")
    shutil.copyfile(BASELINES / "streaming_updates.LICENSE", app / "streaming_updates.LICENSE")
    shutil.copyfile(ROOT / "examples/official_langgraph_basic/host.json", app / "host.json")
    module, cls = (
        ("azure_functions_langgraph.streaming", "StreamingLangGraphApp")
        if true_streaming
        else ("azure_functions_langgraph", "LangGraphApp")
    )
    (app / "function_app.py").write_text(
        f"from {module} import {cls}\nfrom upstream_graph import graph\n"
        f"langgraph_app = {cls}()\nlanggraph_app.register(graph=graph, name='official_streaming')\n"
        "from streaming_modes import graph as modes_graph\n"
        "langgraph_app.register(graph=modes_graph(), name='official_streaming_modes')\n"
        "app = langgraph_app.function_app\n"
    )
    from parity_cases.streaming_delivery import stage_gate

    stage_gate(app, true_streaming)
