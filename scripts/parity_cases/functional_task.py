"""Faithful Functional API probe: incompatibility is evidence, never a parity pass."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
import shutil
from types import ModuleType
from typing import Final

import azure.functions as func
from certify_upstream_examples import BASELINES, ROOT, load_file
from parity_report import Evidence, fingerprint
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp

Transport = Callable[[str, dict[str, JsonValue]], tuple[int, str]]

SOURCE_SHA256: Final = "ce4b2da999afa337199dbea0afff2e9400c21caa3f1412a43542c76f8074580b"
BLOCKER: Final = (
    "Functional API Pregel registers, but scalar invoke and null replay receive 422 dict_type; "
    "state serialization replaces native scalar 6 with {}. Hosted task/replay parity blocked."
)
STATE_THREAD: Final = "functional-state-probe"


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
    module.my_workflow.invoke(3, {"configurable": {"thread_id": STATE_THREAD}})
    app = LangGraphApp()
    app.register(graph=module.my_workflow, name="parity")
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
    comparisons: dict[str, bool] = {}
    for label, payload in zip(("invoke", "replay"), payloads(), strict=True):
        status, body = transport("invoke", payload)
        parsed = json.loads(body)
        hosted[label] = {"status": status, "detail": parsed.get("detail")}
        comparisons[label] = (
            status == 200
            and parsed.get("output") == native[label if label == "replay" else "output"]
        )
    status, body = transport("state", {})
    state = json.loads(body)
    hosted["state"] = {"status": status, "values": state.get("values")}
    comparisons["state"] = status == 200 and state.get("values") == native["state"]
    comparisons["task_results"] = False
    expected_rejection = {"status": 422, "detail": [{"loc": ["input"], "type": "dict_type"}]}
    reproduced = hosted["invoke"] == hosted["replay"] == expected_rejection and hosted["state"] == {
        "status": 200,
        "values": {},
    }
    return Evidence(
        case_id="functional-task",
        level="local-host" if call else "registered-handler",
        outcome="blocked" if reproduced else "fail",
        blocked_reason=(
            BLOCKER if reproduced else "functional transport changed; inspect reproduction"
        ),
        comparisons=comparisons,
        fingerprints={"native": fingerprint(native), "hosted": fingerprint(hosted)},
        environment=environment(),
        source_diff="Only copyright/source attribution header added; same fixture in both lanes.",
        source_sha256=SOURCE_SHA256,
        model="none; upstream deterministic arithmetic, no substitution",
        backend="InMemorySaver (unchanged)",
        inputs=payloads(),
        not_applicable=("interrupt/resume: selected upstream workflow contains no interrupt",),
        diagnostics={"native": native, "hosted": hosted},
    )


def stage(app: Path) -> None:
    workflow()
    shutil.copyfile(BASELINES / "functional_task.py", app / "functional_task.py")
    shutil.copyfile(BASELINES / "functional_task.LICENSE", app / "functional_task.LICENSE")
    shutil.copyfile(ROOT / "examples/official_langgraph_basic/host.json", app / "host.json")
    (app / "function_app.py").write_text(
        "from functional_task import my_workflow\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        f"my_workflow.invoke(3, {{'configurable': {{'thread_id': {STATE_THREAD!r}}}}})\n"
        "langgraph_app = LangGraphApp()\n"
        "langgraph_app.register(graph=my_workflow, name='official_functional')\n"
        "app = langgraph_app.function_app\n"
    )
