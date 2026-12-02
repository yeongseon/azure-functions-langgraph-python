"""Load the pinned graph without its driver; observe node entry without changing nodes."""

from __future__ import annotations

from collections import Counter
import hashlib
import importlib
from pathlib import Path
import tempfile
from types import ModuleType
from typing import Final
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from pydantic import JsonValue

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
