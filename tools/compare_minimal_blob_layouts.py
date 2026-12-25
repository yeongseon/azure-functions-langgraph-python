"""Offline-only layout comparison for #1098/#1104; not a CheckpointSaver.

Reuses the existing service primitive probe's Ops, budget, emulator endpoint,
SDK API version and outcome normalization. No real-Azure option. Counts SDK
calls and serialized request/response body bytes, not wire requests or billing.

The ``v1`` rows run the same rounds through ``AzureBlobCheckpointSaver`` and count
its HTTP requests and body bytes at the transport (LIST bytes are response XML).
V1 has no fencing, so it has no safety checks or authority cap here.
Run from tools/ alongside blob_fencing_probe.py against disposable Azurite.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import asdict, dataclass
import json
import platform
import time
from typing import Any
from uuid import uuid4

from azure.core.pipeline.transport import AioHttpTransport, RequestsTransport
from azure.storage.blob import ContainerClient
from azure.storage.blob.aio import ContainerClient as AioContainerClient
from benchmark_blob_checkpointer import classify
from blob_fencing_probe import (
    API_VERSION,
    AZURITE_CONNECTION,
    Budget,
    Ops,
    attempt,
    outcome,
)

from azure_functions_langgraph.checkpointers.azure_blob import AzureBlobCheckpointSaver

CAP = 256 * 1024  # experimental bound, not a proposed production default
WORKLOADS = ((4, 256), (32, 1024), (32, 8192))  # (rounds, bytes per entry)


def require(condition: bool, failure: str) -> None:
    """Fail the run even under ``python -O``, which strips ``assert``."""
    if not condition:
        raise AssertionError(failure)


def encode(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode()


@dataclass
class Counts:
    gets: int = 0
    puts: int = 0
    read_bytes: int = 0
    write_bytes: int = 0
    commits: int = 0
    largest_authority: int = 0


class Layout:
    """Toy transaction layout; keys stand in for namespace/checkpoint/pending identities."""

    def __init__(self, ops: Ops, thread: str, flat: bool) -> None:
        self.ops, self.thread, self.flat = ops, thread, flat
        self.authority = f"{thread}/authority"
        self.count = Counts()

    async def init(self) -> Any:
        await self.ops.put(self.authority, encode({"entries": {}, "last": None}), overwrite=False)
        return await self.ops.acquire(self.authority, seconds=60)

    async def read_root(self) -> tuple[dict[str, Any], str]:
        data, etag = await self.ops.read(self.authority)
        self.count.gets += 1
        self.count.read_bytes += len(data)
        return json.loads(data), etag

    async def stage(self, root: dict[str, Any], changes: dict[str, str], op_id: str) -> bytes:
        entries = dict(root["entries"])
        # Nonnegative pending slots use first-write-wins; the modeled -1 mapped slot overwrites.
        changes = {k: v for k, v in changes.items() if not (k.endswith(":0") and k in entries)}
        names = {k: f"{self.thread}/objects/{op_id}/{i}" for i, k in enumerate(changes)}
        entries.update(names if self.flat else changes)
        payload = encode({"entries": entries, "last": op_id})
        if len(payload) > CAP:
            raise OverflowError("bounded authority exceeds experimental cap")
        if self.flat:
            for k, v in changes.items():
                data = encode(v)
                await self.ops.put(names[k], data, overwrite=False)
                self.count.puts += 1
                self.count.write_bytes += len(data)
        return payload

    async def publish(self, payload: bytes, lease: Any, etag: str) -> None:
        await self.ops.put(self.authority, payload, lease=lease.id, etag=etag)
        self.count.puts += 1
        self.count.write_bytes += len(payload)
        self.count.largest_authority = max(self.count.largest_authority, len(payload))
        self.count.commits += 1

    async def commit(self, changes: dict[str, str], lease: Any, op_id: str) -> None:
        root, etag = await self.read_root()
        payload = await self.stage(root, changes, op_id)
        await self.publish(payload, lease, etag)

    async def logical(self) -> dict[str, str]:
        root, _ = await self.read_root()
        if not self.flat:
            return root["entries"]
        entries = {}
        for k, name in root["entries"].items():
            data, _ = await self.ops.read(name)
            self.count.gets += 1
            self.count.read_bytes += len(data)
            entries[k] = json.loads(data)
        return entries


async def safety(ops: Ops, flat: bool) -> list[str]:
    a = Layout(ops, f"safety-{uuid4().hex[:8]}", flat)
    old = await a.init()
    await a.commit({"root:1:checkpoint": "initial", "root:1:task:0": "first"}, old, "first")
    await a.commit(
        {
            "root:1:task:0": "ignored",
            "root:1:task:-1": "special",
            "child:2:checkpoint": "child",
        },
        old,
        "second",
    )
    await a.commit({"root:1:task:-1": "replacement"}, old, "third")
    expected = {
        "root:1:checkpoint": "initial",
        "root:1:task:0": "first",
        "root:1:task:-1": "replacement",
        "child:2:checkpoint": "child",
    }
    require(await a.logical() == expected, "pending or namespace membership changed")
    checks = ["pending first-wins / mapped overwrite / namespace history"]
    root, etag = await a.read_root()
    late = await a.stage(root, {"root:3:checkpoint": "late"}, "late")
    require("root:3:checkpoint" not in await a.logical(), "staged object became visible")
    checks.append("unpublished staging not logically visible")
    await ops.break_lease(old)
    successor = await ops.acquire(a.authority, seconds=60)
    _, error = await attempt(a.publish(late, old, etag))
    require(outcome(error).startswith("412/"), f"old lease with unchanged ETag: {outcome(error)}")
    checks.append("old lease rejected immediately after successor grant, unchanged ETag")
    require("root:3:checkpoint" not in await a.logical(), "rejected publication became visible")
    payload = await a.stage(root, {"root:4:checkpoint": "successor"}, "accepted")
    await a.publish(payload, successor, etag)
    _, error = await attempt(a.publish(late, successor, etag))
    require(outcome(error).startswith("412/"), f"same-owner stale ETag: {outcome(error)}")
    checks.append("same-owner stale ETag rejected")
    now, _ = await a.read_root()
    require(now["last"] == "accepted", "successor publication was not observed")
    checks.append("immediate lost-response observation, no blind retry")
    await a.commit({"root:5:checkpoint": "later"}, successor, "later")
    later, _ = await a.read_root()
    # A single receipt cannot prove an earlier ambiguous operation.
    require(later["last"] != "accepted", "later revision kept the earlier receipt")
    checks.append("later revision requires unknown outcome unless evidence retained")
    b = Layout(ops, f"independent-{uuid4().hex[:8]}", flat)
    b_lease = await b.init()
    await b.commit({"root:1:checkpoint": "other thread"}, b_lease, "other")
    require((await b.logical())["root:1:checkpoint"] == "other thread", "second thread lost data")
    require((await a.logical())["root:1:checkpoint"] == "initial", "threads are not isolated")
    checks.append("distinct threads isolated")
    try:
        # Force a root which exceeds CAP without writing a huge staging payload.
        huge = {"entries": {"x" * (CAP + 1): "data"}, "last": None}
        await a.stage(huge, {}, "oversize")
    except OverflowError:
        checks.append("authority cap refusal before staging")
    else:
        raise AssertionError("oversize root was accepted")
    return checks


async def workload(ops: Ops, flat: bool, history: int, size: int) -> dict[str, Any]:
    layout = Layout(ops, f"work-{uuid4().hex[:8]}", flat)
    lease = await layout.init()
    t0 = time.perf_counter()
    committed = 0
    for i in range(history):
        if i and i % 20 == 0:
            await ops.renew(lease)  # setup/lease operations excluded from body-count comparison
        p = "x" * size
        ns = "root" if i % 2 == 0 else "child"
        try:
            await layout.commit({f"{ns}:{i}:checkpoint": p}, lease, f"checkpoint-{i}")
            await layout.commit(
                {f"{ns}:{i}:task:0": p, f"{ns}:{i}:task:-1": p}, lease, f"pending-{i}"
            )
        except OverflowError:
            break
        committed += 1
    mutation_ms = round((time.perf_counter() - t0) * 1000, 1)
    mutation = asdict(layout.count)
    before = Counts(**mutation)
    contents = await layout.logical()
    return {
        "mode": ops.mode,
        "layout": "flat" if flat else "whole",
        "requested_history": history,
        "completed_checkpoint_pending_pairs": committed,
        "payload_bytes_per_entry": size,
        "mutation": mutation,
        "mutation_ms_one_local_sample": mutation_ms,
        "full_read_gets": layout.count.gets - before.gets,
        "full_read_bytes": layout.count.read_bytes - before.read_bytes,
        "visible_entries": len(contents),
        "authority_cap_bytes": CAP,
    }


async def v1_workload(mode: str, history: int, size: int) -> dict[str, Any]:
    """Run the same checkpoint / pending-write rounds through the current V1 saver."""
    tally: Counter[str] = Counter()

    def count(request: Any, response: Any) -> None:
        kind = classify(request.method, request.url, request.headers)
        tally["PUT" if kind == "PUT*" else kind] += 1
        tally["write_bytes"] += int(request.headers.get("Content-Length") or 0)
        length = response.headers.get("Content-Length")
        if request.method == "GET":
            tally["read_bytes"] += int(length) if length else len(response.body())

    class Sync(RequestsTransport):  # type: ignore[misc]
        def send(self, request: Any, **kwargs: Any) -> Any:
            response = super().send(request, **kwargs)
            count(request, response)
            return response

    class Aio(AioHttpTransport):  # type: ignore[misc]
        async def send(self, request: Any, **kwargs: Any) -> Any:
            response = await super().send(request, **kwargs)
            if not response.headers.get("Content-Length"):
                await response.load_body()
            count(request, response)
            return response

    name = f"v1-{uuid4().hex[:12]}"
    container = ContainerClient.from_connection_string(AZURITE_CONNECTION, name, transport=Sync())
    container.create_container()
    aio = AioContainerClient.from_connection_string(AZURITE_CONNECTION, name, transport=Aio())
    try:
        saver = AzureBlobCheckpointSaver(container_client=container, aio_container_client=aio)
        tally.clear()
        value = "x" * size
        t0 = time.perf_counter()
        for i in range(history):
            ns = "" if i % 2 == 0 else "child"
            config = {"configurable": {"thread_id": "t", "checkpoint_ns": ns}}
            versions = {"data": f"{i + 1:032}.{0:016d}"}
            checkpoint = {
                "v": 1,
                "id": f"1f000000-0000-6000-8000-{i:012d}",
                "ts": "2026-01-01T00:00:00+00:00",
                "channel_values": {"data": value},
                "channel_versions": versions,
                "versions_seen": {},
                "updated_channels": None,
            }
            writes = [("data", value), ("__error__", value)]
            metadata = {"source": "loop", "step": i, "parents": {}}
            if mode == "sync":
                saved = saver.put(config, checkpoint, metadata, versions)
                saver.put_writes(saved, writes, f"task-{i}")
            else:
                saved = await saver.aput(config, checkpoint, metadata, versions)
                await saver.aput_writes(saved, writes, f"task-{i}")
        mutation_ms = round((time.perf_counter() - t0) * 1000, 1)
        mutation = dict(tally)
        tally.clear()
        seen = writes_seen = 0
        for ns in ("", "child"):
            config = {"configurable": {"thread_id": "t", "checkpoint_ns": ns}}
            if mode == "sync":
                tuples = list(saver.list(config))
            else:
                tuples = [item async for item in saver.alist(config)]
            seen += len(tuples)
            writes_seen += sum(len(item.pending_writes or []) for item in tuples)
        require((seen, writes_seen) == (history, 2 * history), "V1 lost checkpoints or writes")
        return {
            "mode": mode,
            "layout": "v1",
            "requested_history": history,
            "completed_checkpoint_pending_pairs": history,
            "payload_bytes_per_entry": size,
            "mutation": {k: mutation.get(k, 0) for k in ("GET", "HEAD", "PUT", "LIST")},
            "mutation_write_bytes": mutation.get("write_bytes", 0),
            "mutation_read_bytes": mutation.get("read_bytes", 0),
            "mutation_ms_one_local_sample": mutation_ms,
            "full_read": {k: tally.get(k, 0) for k in ("GET", "HEAD", "PUT", "LIST")},
            "full_read_bytes": tally.get("read_bytes", 0),
        }
    finally:
        await aio.close()
        container.delete_container()
        container.close()


async def main() -> None:
    report: dict[str, Any] = {
        "target": "azurite-only",
        "api_version": API_VERSION,
        "python": platform.python_version(),
        "checks": [],
        "rows": [],
    }
    for mode in ("sync", "async"):
        ops = Ops(mode, AZURITE_CONNECTION, f"minimal-{uuid4().hex}", Budget(240, 10000))
        created = False
        try:
            await ops.create_container({"purpose": "minimal-layout-offline"})
            created = True
            for flat in (False, True):
                label = "flat" if flat else "whole"
                try:
                    result = await safety(ops, flat)
                    report["checks"].append({"mode": mode, "layout": label, "passed": result})
                except Exception as exc:
                    report["checks"].append({"mode": mode, "layout": label, "failure": str(exc)})
                for history, size in WORKLOADS:
                    report["rows"].append(await workload(ops, flat, history, size))
            for history, size in WORKLOADS:
                report["rows"].append(await v1_workload(mode, history, size))
        finally:
            if created:
                await ops.delete_container()
            await ops.close()
    print(json.dumps(report, indent=2))
    if any("failure" in c for c in report["checks"]):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
