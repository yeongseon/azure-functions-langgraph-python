"""Load the pinned graph without its driver; observe node entry without changing nodes."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import tempfile
from types import ModuleType
from typing import Final
from uuid import UUID

import azure.functions as func
from langchain_core.callbacks import BaseCallbackHandler
from pydantic import JsonValue

from azure_functions_langgraph import LangGraphApp

SOURCE: Final = Path(__file__).resolve().parents[1] / "upstream_baselines/interrupt-original.txt"
DRIVER: Final = '\nconfig = {"configurable"'


class NodeTrace(BaseCallbackHandler):
    def __init__(self) -> None:
        self.entries: Counter[str] = Counter()

    def on_chain_start(
        self,
        serialized: dict[str, JsonValue] | None,
        inputs: JsonValue,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, JsonValue] | None = None,
        **kwargs: JsonValue,
    ) -> None:
        node = (metadata or {}).get("langgraph_node")
        if node in ("approval", "proceed", "cancel"):
            self.entries[str(node)] += 1


def load_graph() -> tuple[ModuleType, NodeTrace]:
    source = SOURCE.read_text()
    graph_source = source.split(DRIVER)[0]
    with tempfile.TemporaryDirectory(prefix="interrupt-baseline-") as temporary:
        path = Path(temporary) / "approval.py"
        path.write_text(graph_source)
        module = importlib.import_module("certify_upstream_examples").load_file(
            path, "_official_interrupt"
        )
    trace = NodeTrace()
    setattr(module, "graph", module.graph.with_config(callbacks=[trace]))
    return module, trace


def source_hash() -> str:
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()


def handler_transport() -> Callable[[str, dict[str, JsonValue]], tuple[int, str]]:
    module, trace = load_graph()
    app = LangGraphApp(authorize=lambda context: context.thread_id != "stream-forbidden")
    app.register(graph=module.graph, name="parity")
    handlers = {
        function.get_function_name(): function.get_user_function()
        for function in app.function_app.get_functions()
    }

    def call(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        if operation == "trace":
            return 200, json.dumps(
                {
                    **trace.entries,
                    "interrupt_ids": {
                        thread: [
                            item.id
                            for task in module.graph.get_state(
                                {"configurable": {"thread_id": thread}}
                            ).tasks
                            for item in task.interrupts
                        ]
                        for thread in ("approval-true", "approval-false", "stream-v1", "stream-v2")
                    },
                }
            )
        thread = str(payload.get("thread_id", ""))
        state = operation == "state"
        response = handlers[f"aflg_parity_{operation}"](
            func.HttpRequest(
                method="GET" if state else "POST",
                url=f"/{operation}",
                headers={"Content-Type": "application/json"},
                route_params={"thread_id": thread},
                body=b"" if state else json.dumps(payload).encode(),
            )
        )
        return response.status_code, response.get_body().decode()

    return call


def stage(app: Path) -> None:
    (app / "interrupt_graph.py").write_text(SOURCE.read_text().split(DRIVER)[0])
    shutil.copyfile(SOURCE.with_name("interrupt.LICENSE"), app / "interrupt.LICENSE")
    shutil.copyfile(Path(__file__), app / "interrupt_trace.py")
    shutil.copyfile(
        SOURCE.parents[2] / "examples/official_langgraph_basic/host.json", app / "host.json"
    )
    (app / "function_app.py").write_text(
        "import json\nimport azure.functions as func\n"
        "from azure_functions_langgraph import LangGraphApp\n"
        "from interrupt_graph import graph\nfrom interrupt_trace import NodeTrace\n"
        "trace = NodeTrace()\nlanggraph_app = LangGraphApp(\n"
        "    authorize=lambda context: context.thread_id != 'stream-forbidden')\n"
        "langgraph_app.register(graph=graph.with_config(callbacks=[trace]), "
        "name='official_interrupt')\n"
        "app = langgraph_app.function_app\n"
        "@app.route(route='parity-trace', auth_level=func.AuthLevel.FUNCTION)\n"
        "def parity_trace(req: func.HttpRequest) -> func.HttpResponse:\n"
        "    ids = {thread: [item.id for task in graph.get_state(\n"
        "        {'configurable': {'thread_id': thread}}).tasks for item in task.interrupts]\n"
        "        for thread in ('approval-true', 'approval-false', 'stream-v1', 'stream-v2')}\n"
        "    return func.HttpResponse(json.dumps({**trace.entries, 'interrupt_ids': ids}), "
        "mimetype='application/json')\n"
    )
