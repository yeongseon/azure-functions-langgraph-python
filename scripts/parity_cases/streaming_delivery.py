"""Callback-gated delivery proof: the upstream second node cannot finish early."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Event
from typing import Any, Final

from langchain_core.callbacks import BaseCallbackHandler

TIMEOUT: Final = 15


class DeliveryGate(BaseCallbackHandler):
    raise_error = True

    def __init__(self) -> None:
        self.entered = Event()
        self.released = Event()

    # LangChain's callback boundary includes UUIDs and arbitrary SDK metadata.
    def on_chain_start(
        self, serialized: dict[str, Any], inputs: dict[str, Any], **kwargs: Any
    ) -> None:
        if kwargs.get("name") == "generate_joke":
            self.entered.set()
            if not self.released.wait(TIMEOUT):
                raise TimeoutError("delivery gate was not released")


def stage_gate(app: Path, true_streaming: bool) -> None:
    """Install callback instrumentation and local control routes, never edit graph logic."""
    import shutil

    shutil.copyfile(Path(__file__), app / "streaming_delivery.py")
    response_import = (
        "from azurefunctions.extensions.http.fastapi import JSONResponse, Request\n"
        if true_streaming
        else "from azure.functions import HttpResponse, HttpRequest as Request\n"
    )
    response = "JSONResponse({'ready': True})" if true_streaming else "HttpResponse('{}')"
    source = (app / "function_app.py").read_text()
    source = source.replace(
        "app = langgraph_app.function_app",
        "from streaming_delivery import DeliveryGate\n"
        "gate = DeliveryGate()\n"
        "langgraph_app.register(graph=graph.with_config(callbacks=[gate]), name='delivery')\n"
        "app = langgraph_app.function_app",
    )
    (app / "function_app.py").write_text(
        source + "\n" + response_import + "@app.route(route='parity-gate-entered')\n"
        "def gate_entered(req: Request):\n"
        "    if not gate.entered.wait(15):\n"
        "        raise TimeoutError('second node did not reach gate')\n"
        f"    return {response}\n"
        "@app.route(route='parity-gate-release')\n"
        "def gate_release(req: Request):\n"
        "    gate.released.set()\n"
        f"    return {response}\n"
    )


def probe(port: int, key: str, true_streaming: bool) -> dict[str, bool]:
    from certify_upstream_host import request_text
    from parity_cases.streaming_updates import graph, parse_sse, payloads, stream_v2_blocker

    payload = payloads()[0]
    if stream_v2_blocker() is not None:
        payload = {**payload, "version": "v1"}
    kwargs = {"version": "v2"} if payload["version"] == "v2" else {}
    expected = [
        {"event": "data", "data": json.loads(json.dumps(part))}
        for part in graph().stream(payload["input"], stream_mode="updates", **kwargs)
    ] + [{"event": "end", "data": {}}]

    first = Event()
    frames: list[str] = []
    before_release: list[bool] = []
    released = Event()

    def consume() -> None:
        with closing(HTTPConnection("127.0.0.1", port, timeout=TIMEOUT + 5)) as connection:
            connection.request(
                "POST",
                "/api/graphs/delivery/stream",
                json.dumps(payload),
                {"Content-Type": "application/json", "x-functions-key": key},
            )
            response = connection.getresponse()
            if response.status != 200 or not response.getheader("Content-Type", "").startswith(
                "text/event-stream"
            ):
                raise RuntimeError("delivery probe did not receive SSE")
            while line := response.readline():
                frames.append(line.decode())
                if line in (b"\n", b"\r\n") and not first.is_set():
                    if parse_sse("".join(frames)) != expected[:1]:
                        raise RuntimeError("first dispatched frame is not the expected update")
                    before_release.append(not released.is_set())
                    first.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(consume)
        try:
            if request_text(port, "/api/parity-gate-entered", key=key)[0] != 200:
                raise RuntimeError("gate observation failed")
            if true_streaming and not first.wait(10):
                raise RuntimeError("true HTTP stream buffered while second node was gated")
            if not true_streaming and first.is_set():
                raise RuntimeError("classic SSE unexpectedly delivered before completion")
        finally:
            released.set()
            request_text(port, "/api/parity-gate-release", key=key)
        future.result(timeout=TIMEOUT)
    events = parse_sse("".join(frames))
    return {
        "delivery_gate": before_release == [true_streaming],
        "delivery_complete": events == expected,
    }


def stage_environment(app: Path) -> None:
    source = app / "function_app.py"
    source.write_text(
        source.read_text()
        .replace(
            "import azure.functions as func\n",
            "import azure.functions as func\n"
            "from azurefunctions.extensions.http.fastapi import Request, JSONResponse\n",
        )
        .replace(
            "def parity_environment(req: func.HttpRequest) -> func.HttpResponse:",
            "def parity_environment(req: Request):",
        )
        .replace(
            "    return func.HttpResponse(json.dumps(versions), mimetype='application/json')",
            "    return JSONResponse(versions)",
        )
    )
