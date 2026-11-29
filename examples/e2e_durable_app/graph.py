"""Evidence-recording graph for the Durable real-Azure restart/recovery e2e (#811).

Shape::

    START -> enter -> hold -> effect -> END

Evidence is recorded at two separate boundaries:

* **Activity boundary** (``EvidenceObserver``, a ``RunObserver`` wired into the app): one
  ``attempt`` marker per Activity *delivery*, including deliveries rejected because a previous
  Blob lease is still valid (those never reach a graph node). ``started`` / ``rejected`` label the
  two outcomes. ``activity-finished`` is emitted only after graph invocation has returned (so after
  the ``effect`` node and checkpointing), with its wall-clock finish time in the blob name. A test
  must wait on that marker, never on the in-graph hold marker.
* **Graph-node boundary**: ``enter`` records ``node-enter`` (executions of the first node, kept
  separate from attempts); ``hold`` blocks for ``hold_seconds`` and then records ``hold-finished``
  (the hold elapsing, NOT the Activity completing); ``effect`` is a non-idempotent-tool substitute
  guarded by an idempotency key: every call is logged, but only the first call per key "applies"
  (create-if-absent blob).

Evidence lives in a blob container in the app's own storage account (``AzureWebJobsStorage``) so
it survives host restarts. No secrets, request bodies or hostnames are stored: instance ids are
reduced to a short SHA-256 prefix.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import time
from typing import Any, TypedDict
import uuid

from azure.core.exceptions import ResourceExistsError
from azure.storage.blob import ContainerClient
from langgraph.graph import END, START, StateGraph

from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver
from azure_functions_langgraph.observability import RunContext, RunRejectedReason

EVIDENCE_CONTAINER = os.environ.get("E2E_EVIDENCE_CONTAINER", "e2e-durable-evidence")
CHECKPOINT_CONTAINER = os.environ.get("E2E_CHECKPOINT_CONTAINER", "langgraph-checkpoints")
MAX_HOLD_SECONDS = 600.0
_PROCESS_SALT = uuid.uuid4().hex


class DurableE2EState(TypedDict, total=False):
    run_id: str
    hold_seconds: float
    fail: bool
    entered: str
    completed: str
    effect_applied: bool


def _container(name: str) -> ContainerClient:
    connection = os.environ.get("AzureWebJobsStorage", "")
    if not connection.strip():
        raise RuntimeError(
            "AzureWebJobsStorage is not set or is empty. "
            "Set it in local.settings.json (local) or Function App settings (Azure)."
        )
    client = ContainerClient.from_connection_string(
        connection, name, connection_timeout=3, read_timeout=3, retry_total=0
    )
    try:
        client.create_container()
    except ResourceExistsError:  # pragma: no cover - depends on live Azure state
        pass
    return client


def evidence_container() -> ContainerClient:
    return _container(EVIDENCE_CONTAINER)


def process_tag() -> str:
    """Salted process identity; never expose a PID, start tick or VM identifier.

    Linux /proc/self/stat field 22 is the process start time in clock ticks.
    Split after the final ')' because the comm field can itself contain spaces.
    The private random salt also prevents enumeration of low-entropy PID/start pairs.
    This fixture targets Linux only; missing /proc is an instrumentation failure.
    """
    start = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
    raw = f"{_PROCESS_SALT}:{os.environ.get('WEBSITE_INSTANCE_ID', 'local')}:{os.getpid()}:{start}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _mark(prefix: str, key: str) -> None:
    evidence_container().upload_blob(
        f"{prefix}/{key}/{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}",
        process_tag().encode(),
    )


def enter(state: DurableE2EState) -> dict[str, Any]:
    run_id = state["run_id"]
    _mark("node-enter", run_id)
    return {"entered": run_id}


def hold(state: DurableE2EState) -> dict[str, Any]:
    _mark("hold-started", state["run_id"])
    time.sleep(min(float(state.get("hold_seconds", 0)), MAX_HOLD_SECONDS))
    _mark("hold-finished", state["run_id"])
    return {"completed": state["run_id"]}


def effect(state: DurableE2EState) -> dict[str, Any]:
    if state.get("fail"):
        raise RuntimeError("deliberate e2e failure")
    key = state["run_id"]  # the idempotency key
    _mark("effect-call", key)
    applied = False
    try:
        evidence_container().upload_blob(f"effect-applied/{key}", b"1", overwrite=False)
        applied = True
    except ResourceExistsError:
        pass  # the key already applied this effect: suppressed
    if applied:
        # Optional fault window: effect committed, node result/checkpoint not yet returned.
        # Redelivery skips the hold because the atomic effect claim already exists.
        time.sleep(
            min(float(os.environ.get("E2E_POST_EFFECT_HOLD_SECONDS", "0")), MAX_HOLD_SECONDS)
        )
    return {"effect_applied": applied}


class EvidenceObserver:
    """Records Activity-boundary evidence (see module docstring). Must not raise."""

    def on_run_started(self, ctx: RunContext) -> None:
        _mark("attempt", ctx.run_id)
        _mark("started", ctx.run_id)

    def on_run_rejected(self, ctx: RunContext, reason: RunRejectedReason) -> None:
        _mark("attempt", ctx.run_id)
        _mark("rejected", ctx.run_id)

    def on_run_completed(self, ctx: RunContext) -> None:
        _mark("activity-finished", ctx.run_id)

    def on_run_failed(self, ctx: RunContext, exc: BaseException) -> None:
        _mark("activity-finished", ctx.run_id)


def count_markers(prefix: str, key: str) -> list[str]:
    """Instance tags of every marker under ``prefix/key`` (one entry per marker)."""
    blobs = evidence_container().list_blobs(name_starts_with=f"{prefix}/{key}/")
    return [evidence_container().download_blob(b.name).readall().decode() for b in blobs]


def marker_times_ms(prefix: str, key: str) -> list[int]:
    """Wall-clock epoch milliseconds of every marker under ``prefix/key``, sorted."""
    blobs = evidence_container().list_blobs(name_starts_with=f"{prefix}/{key}/")
    return sorted(int(b.name.rsplit("/", 1)[1].split("-", 1)[0]) for b in blobs)


class Marker(TypedDict):
    time_ms: int
    process_tag: str


def marker_events(prefix: str, key: str) -> list[Marker]:
    """Keep timestamp and process tag paired, including concurrent/redelivered attempts."""
    container = evidence_container()
    return sorted(
        [
            Marker(
                time_ms=int(b.name.rsplit("/", 1)[1].split("-", 1)[0]),
                process_tag=container.download_blob(b.name).readall().decode(),
            )
            for b in container.list_blobs(name_starts_with=f"{prefix}/{key}/")
        ],
        key=lambda marker: marker["time_ms"],
    )


def effect_applied_count(key: str) -> int:
    return sum(1 for _ in evidence_container().list_blobs(name_starts_with=f"effect-applied/{key}"))


def evidence_snapshot(key: str) -> dict[str, Any]:
    """One client/list per snapshot; derive counts and timestamps from the same reads.

    This container is owned by a short-lived test app, not an unbounded production
    store. Filtering its listing avoids repeated per-kind create/list/download calls.
    """
    kinds = (
        "attempt",
        "started",
        "rejected",
        "node-enter",
        "hold-started",
        "hold-finished",
        "activity-finished",
        "effect-call",
    )
    markers: dict[str, list[Marker]] = {kind: [] for kind in kinds}
    applied = 0
    container = evidence_container()
    try:
        for blob in container.list_blobs():
            parts = blob.name.split("/")
            if parts == ["effect-applied", key]:
                applied += 1
            elif len(parts) == 3 and parts[1] == key and parts[0] in markers:
                markers[parts[0]].append(
                    Marker(
                        time_ms=int(parts[2].split("-", 1)[0]),
                        process_tag=container.download_blob(blob.name).readall().decode(),
                    )
                )
    finally:
        container.close()
    for events in markers.values():
        events.sort(key=lambda event: event["time_ms"])
    aliases = {
        "attempts": "attempt",
        "started": "started",
        "rejected": "rejected",
        "node_entries": "node-enter",
        "hold_finished": "hold-finished",
        "completions": "activity-finished",
        "effect_calls": "effect-call",
    }
    return {
        "run_id": key,
        **{
            name: [event["process_tag"] for event in markers[kind]]
            for name, kind in aliases.items()
        },
        "completion_times_ms": [event["time_ms"] for event in markers["activity-finished"]],
        "effects_applied": applied,
        "markers": markers,
    }


builder = StateGraph(DurableE2EState)
builder.add_node("enter", enter)
builder.add_node("hold", hold)
builder.add_node("effect", effect)
builder.add_edge(START, "enter")
builder.add_edge("enter", "hold")
builder.add_edge("hold", "effect")
builder.add_edge("effect", END)


def build_graph() -> Any:
    saver = AzureBlobCheckpointSaver(container_client=_container(CHECKPOINT_CONTAINER))
    return builder.compile(checkpointer=saver)
