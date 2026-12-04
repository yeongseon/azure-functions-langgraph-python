"""Faithful Functional API probe through opt-in JSON invoke and state handlers."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
from inspect import signature
import json
from pathlib import Path
import shutil
from types import ModuleType
from typing import Final

import anyio
import azure.functions as func
from certify_upstream_examples import BASELINES, ROOT, load_file
from parity_report import Evidence, fingerprint
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph._execution_plan import negotiate_version
from azure_functions_langgraph.protocols import LangGraphLike

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]

SOURCE_SHA256: Final = "ce4b2da999afa337199dbea0afff2e9400c21caa3f1412a43542c76f8074580b"
STATE_THREAD: Final = "workflow-1"


def workflow() -> ModuleType:
    source = BASELINES / "functional_task.py"
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("functional upstream fixture changed; reverify pinned source")
    return load_file(source, "_parity_functional_task")


def payloads() -> list[dict[str, JsonValue]]:
    config: dict[str, JsonValue] = {"configurable": {"thread_id": "workflow-1"}}
    return [{"input": 3, "config": config}, {"input": None, "config": config}]


def native_probe() -> dict[str, JsonValue]:
    module = workflow()
    graph = module.my_workflow
    config = {"configurable": {"thread_id": "workflow-1"}}
    output = graph.invoke(3, config)
    state = graph.get_state(config)
    history = list(graph.get_state_history(config))
    task_results = [
        value
        for checkpoint in module.checkpointer.list(config)
        for _, channel, value in checkpoint.pending_writes
        if channel == "__return__"
    ]
    replay = graph.invoke(None, history[-1].config)
    completed_resume = graph.invoke(None, graph.get_state(config).config)
    return {
        "output": output,
        "task_results": task_results,
        "state": state.values,
        "replay": replay,
        "completed_resume": completed_resume,
        "history": [{"values": item.values, "next": list(item.next)} for item in history],
        "isolated_state": graph.get_state({"configurable": {"thread_id": "isolated"}}).values,
        "checkpointer_preserved": graph.checkpointer is module.checkpointer,
    }


def handler_transport() -> Transport:
    module = workflow()
    app = LangGraphApp()
    options = {"native_json": True} if "native_json" in signature(app.register).parameters else {}
    app.register(graph=module.my_workflow, name="parity", **options)
    handlers = {
        function.get_function_name(): function.get_user_function()
        for function in app.function_app.get_functions()
    }

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        state = operation == "state"
        response = handlers[f"aflg_parity_{operation}"](
            func.HttpRequest(
                method="GET" if state else "POST",
                url=f"/{operation}",
                headers={"Content-Type": "application/json"},
                route_params={"thread_id": STATE_THREAD} if state else {},
                body=b"" if state else json.dumps(payload).encode(),
            )
        )
        return response.status_code, response.get_body().decode()

    return call


def stream_transport(
    graph: LangGraphLike, *, native_json: bool, true_streaming: bool, async_mode: bool
) -> Transport:
    from azure_functions_langgraph.streaming import StreamingLangGraphApp

    from .streaming_updates import Request

    app = StreamingLangGraphApp() if true_streaming else LangGraphApp()
    app.register(graph, "parity", native_json=native_json, async_mode=async_mode)
    handler = next(
        fn.get_user_function()
        for fn in app.function_app.get_functions()
        if fn.get_function_name() == "aflg_parity_stream"
    )

    async def collect(payload: dict[str, JsonValue]) -> tuple[int, str]:
        if true_streaming:
            response = await handler(Request(payload))
            body = (
                "".join([frame async for frame in response.body_iterator])
                if hasattr(response, "body_iterator")
                else response.body.decode()
            )
        else:
            request = func.HttpRequest(
                method="POST", url="/stream", body=json.dumps(payload).encode()
            )
            response = await handler(request) if async_mode else handler(request)
            body = response.get_body().decode()
        return response.status_code, body

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation != "stream":
            raise ValueError("stream probe must not invoke")
        return anyio.run(collect, payload)

    return call


def stream_parity(call: Transport) -> dict[str, JsonValue]:
    from .streaming_updates import parse_sse

    graph = workflow().my_workflow
    comparisons: dict[str, JsonValue] = {}
    for output_version in ("v1", "v2"):
        kwargs, error = negotiate_version(graph.stream, output_version, "parity")
        config = {"configurable": {"thread_id": f"functional-stream-{output_version}"}}
        for label, value in (("scalar", 3), ("continuation", None)):
            payload: dict[str, JsonValue] = {
                "input": value,
                "config": config,
                "version": output_version,
                "stream_mode": "values",
            }
            status, body = call("stream", payload)
            key = f"{output_version}:{label}"
            if error:
                comparisons[key] = status == 422
                continue
            direct = list(graph.stream(value, config, stream_mode="values", **kwargs))
            expected = [{"event": "data", "data": part} for part in json.loads(json.dumps(direct))]
            expected.append({"event": "end", "data": {}})
            try:
                comparisons[key] = status == 200 and parse_sse(body) == expected
            except (ValueError, RuntimeError):
                comparisons[key] = False
        for label, payload in (
            ("missing", {}),
            ("both", {"input": None, "command": {"resume": False}, "config": config}),
        ):
            status, _ = call("stream", payload)
            comparisons[f"{output_version}:{label}"] = status == 422
    return {"comparisons": comparisons, "outcome": "pass" if all(comparisons.values()) else "fail"}


def run(call: Transport | None = None) -> Evidence:
    from certify_parity import environment

    native = native_probe()
    expected: dict[str, JsonValue] = {
        "output": 6,
        "task_results": [6],
        "state": 6,
        "replay": 6,
        "completed_resume": 6,
        "history": [{"values": 6, "next": []}, {"values": None, "next": ["my_workflow"]}],
        "isolated_state": {},
        "checkpointer_preserved": True,
    }
    if native != expected:
        raise RuntimeError("native functional task/checkpoint/replay fixture failed")
    transport = call or handler_transport()
    hosted: dict[str, JsonValue] = {}
    expected_hosted: dict[str, JsonValue] = {
        "invoke": {"status": 200, "output": 6},
        "continuation": {"status": 200, "output": 6},
        "state": {"status": 200, "values": 6},
        "missing_input": {"status": 422, "detail": [{"loc": ["input"], "type": "missing"}]},
        "both_keys": {
            "status": 422,
            "detail": [{"loc": [], "type": "value_error"}],
            "command_only_status": 200,
            "command_only_output": 6,
        },
    }
    for label, payload in zip(("invoke", "continuation"), payloads(), strict=True):
        status, body = transport("invoke", payload)
        parsed = json.loads(body)
        hosted[label] = {"status": status, "output": parsed.get("output")}
    status, body = transport("state", {"thread_id": STATE_THREAD})
    state = json.loads(body)
    hosted["state"] = {"status": status, "values": state.get("values")}
    command: dict[str, JsonValue] = {
        "command": {"resume": False},
        "config": {"configurable": {"thread_id": STATE_THREAD}},
    }
    command_status, command_body = transport("invoke", command)
    command_output = json.loads(command_body)
    for label, invalid in (
        ("missing_input", {}),
        ("both_keys", {"input": None, **command}),
    ):
        status, body = transport("invoke", invalid)
        try:
            rejection = json.loads(body)
        except json.JSONDecodeError:
            rejection = None
        rejection_result: dict[str, JsonValue] = {
            "status": status,
            "detail": rejection.get("detail") if isinstance(rejection, dict) else None,
        }
        if label == "both_keys":
            rejection_result.update(
                command_only_status=command_status, command_only_output=command_output.get("output")
            )
        hosted[label] = rejection_result
    comparisons = {key: hosted[key] == expected_hosted[key] for key in expected_hosted}
    supported = "native_json" in signature(LangGraphApp.register).parameters
    streams = stream_parity(transport)
    return Evidence(
        case_id="functional-task",
        level="local-host" if call else "registered-handler",
        outcome=("pass" if all(comparisons.values()) and streams["outcome"] == "pass" else "fail")
        if supported
        else "blocked",
        blocked_reason=None if supported else "installed wheel lacks native_json registration",
        comparisons=comparisons,
        fingerprints={"native": fingerprint(expected_hosted), "hosted": fingerprint(hosted)},
        environment=environment(),
        source_diff="Only copyright/source attribution header added; same fixture in both lanes.",
        source_sha256=SOURCE_SHA256,
        model="none; upstream deterministic arithmetic, no substitution",
        backend="InMemorySaver (unchanged)",
        inputs=payloads(),
        not_applicable=(
            "interrupt/resume: selected upstream workflow contains no interrupt",
            "hosted task writes/history and historical checkpoint replay: not inspected; "
            "checkpoint_id requires explicit config allowlisting",
        ),
        diagnostics={"native": native, "hosted": hosted, "streams": streams},
    )


def stage(app: Path) -> None:
    workflow()
    shutil.copyfile(BASELINES / "functional_task.py", app / "functional_task.py")
    shutil.copyfile(BASELINES / "functional_task.LICENSE", app / "functional_task.LICENSE")
    shutil.copyfile(ROOT / "examples/official_langgraph_basic/host.json", app / "host.json")
    (app / "function_app.py").write_text(
        "from inspect import signature\n"
        "from functional_task import my_workflow\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        "langgraph_app = LangGraphApp()\n"
        "options = {'native_json': True} if 'native_json' in "
        "signature(langgraph_app.register).parameters else {}\n"
        "langgraph_app.register(graph=my_workflow, name='official_functional', **options)\n"
        "app = langgraph_app.function_app\n"
    )
