# Operations & API Surface

This page consolidates the operational details of three subsystems whose behavior
was previously only discoverable by reading source and examples:

1. [Distributed thread locks](#distributed-thread-locks) — coordinating
   `(graph_name, thread_id)` access across Function App instances.
2. [Streaming guarantees & failure modes](#streaming-guarantees-failure-modes) —
   what the buffered SSE endpoints promise and how they fail.
3. [RunCreate field → status mapping](#runcreate-field-status-mapping) — why the
   platform (`/threads/.../runs`) endpoints return 501 / 422 / 409.

For the full request/response reference, see the [API Reference](api.md).

---

## HTTP request error contract

Native, Platform-compatible, true-streaming, and Durable HTTP endpoints use
`400 Bad Request` for malformed JSON, wrong top-level JSON shapes, and
structural depth or node-count limits. They use `413 Content Too Large` when
the raw body exceeds `max_request_body_bytes`, and `422 Unprocessable Content`
when valid JSON fails a Pydantic request contract.

Validation details contain only stable `loc` and `type` fields. Rejected
values, Pydantic context, and documentation URLs are never returned. Each
surface keeps its established error envelope: native and true-streaming use
`{"error":"error","detail":...}`, Platform-compatible routes use
`{"detail":...}`, and Durable routes use `{"error":...}`. Graph and storage
failures remain sanitized `500` responses; request bodies are not logged.

HTTP ingress accepts `X-Request-ID` only when it matches
`[A-Za-z0-9._-]{1,64}`; missing or unsafe values are replaced with a random
UUID hex identifier. The resulting ID is the run observer's `run_id`, is
returned in the `X-Request-ID` response header, and is included in sanitized
JSON errors and SSE error metadata. Request IDs are derived only from headers,
never from request payloads.

Platform assistant search, thread search, and thread history additionally cap
caller-supplied result limits with `max_platform_result_limit` (default `100`).
This protects response and history enumeration size, but Azure Table metadata
filtering remains a client-side scan: the store may still read all candidate
entities before filtering and slicing. Use selective schemas and avoid
high-cardinality metadata scans on large tables.

---

## Distributed thread locks

### Thread-store run-lock migration

`ThreadStore.try_acquire_run_lock()` now returns a `Thread` carrying an opaque
`lock_token` and `lock_expires_at`. Custom stores must persist those fields,
implement `renew_run_lock(thread_id, owner_token) -> bool`, and accept
`owner_token` in `release_run_lock`. Release must use compare-and-swap and must
leave the current owner untouched when a stale token arrives, and return the
thread as it stands after the call (the requested status with the token
cleared after an applied release, the unchanged current thread after a stale
one). Platform runs and state updates pass the acquired token back on release
and fail one whose release was not applied; stores that omit the new methods no
longer satisfy the public `ThreadStore` protocol. A store can also implement the
optional `ReleaseOutcomeProvider` (`release_run_lock_outcome`, returning a
`RunLockReleaseOutcome(thread, applied)`) so the handler gets an exact answer
even when another owner already left the thread at the requested status; the
bundled stores do. Without it the returned thread is all the handler has.

### Atomic metadata merge

`ThreadStore.update(thread_id, metadata=...)` replaces the thread's whole metadata map. Platform
handlers merge a request's metadata (`PATCH /threads/{id}`, and the metadata a run carries) into
the existing keys, and a handler that reads the thread, merges in its own copy and writes the
result back silently drops any key another request added in between. A store can close that
race by implementing the optional `MetadataMergeProvider`: `merge_metadata(thread_id, patch)`
merges `patch` into the metadata as it stands when the write is applied (for one key the last
writer wins; every other field of the thread is untouched except `updated_at`, which advances
as it does for `update`), returns the updated `Thread` and raises `KeyError` for a missing
thread. The bundled in-memory and Azure Table stores implement it (the Table store inside its
ETag retry loop, re-deriving the merge from the fresh row on each attempt), and the handlers use
it when it is present. A store without it keeps working with the earlier read, merge and
`update` sequence, which is not protected against that race.

A patch that succeeds is applied on top of whatever the thread holds at that moment: it never
removes a key it does not set, and its keys survive concurrent patches of other keys. After
three conflicting attempts the Table store gives up, and `PATCH /threads/{id}` answers a
sanitized `500` (the cause is logged) without applying that patch.

If you subclass a bundled store: `InMemoryThreadStore.merge_metadata` writes through
`self.update`, so an override of `update` still sees every metadata write.
`AzureTableThreadStore.merge_metadata` runs its own read-modify-write loop and does **not** call
`update`; a subclass that overrides `update` to intercept metadata writes must override
`merge_metadata` as well.

The native `invoke` / `stream` endpoints guard concurrent access to the same
`(graph_name, thread_id)` so that single-writer checkpointers (for example
`AzureBlobCheckpointSaver`) never see racing writes for one thread.

### The `ThreadLock` protocol

`azure_functions_langgraph.locks.ThreadLock` is a `runtime_checkable`
[`Protocol`][protocol] with two methods:

| Method | Signature | Contract |
| --- | --- | --- |
| `acquire` | `acquire(graph_name: str, thread_id: str, timeout: float = 0.0) -> str \| None` | Attempt an exclusive lock. `timeout=0.0` (default) is non-blocking; positive values block up to `timeout` seconds. Returns an opaque, non-empty **owner token** on success and `None` if the lock is held elsewhere (same process **or**, for distributed backends, another instance). |
| `release` | `release(graph_name: str, thread_id: str, token: str) -> None` | Release a lock previously acquired with `acquire`, passing back its owner token. A token that does not match the current owner is a no-op, so a stale caller cannot free a lock a newer execution holds. Must be safe to call even when the lock is not held — implementations log at DEBUG rather than raising, so a handler's `finally` never masks the underlying request failure. |

Two implementations ship in the box:

| Backend | Class | Scope |
| --- | --- | --- |
| In-process (default) | `InProcessThreadLock` | Correct **only within a single Python worker process**. |
| Distributed | `AzureBlobLeaseThreadLock` | Correct across instances via Azure Blob lease compare-and-swap. |

Any third-party backend (Redis, Cosmos DB, …) that satisfies the protocol can be
plugged in via `LangGraphApp(thread_lock=...)`.

!!! warning "The default is single-process only"
    Azure Functions Flex Consumption and Elastic Premium plans scale horizontally.
    Two Function App instances processing requests for the same `thread_id` will
    silently race under the in-process default. **Multi-instance deployments must
    supply a distributed backend.** See the
    [production guide](production-guide.md) scale-out matrix.

### `AzureBlobLeaseThreadLock`

Coordinates locking across instances by holding an exclusive Azure Blob **lease**
on a per-thread marker blob. Each `(graph_name, thread_id)` maps to one blob;
acquiring the lock means holding its lease, releasing the lock releases the lease.

Requires the optional dependency:

```bash
pip install azure-functions-langgraph[azure-blob]
```

#### Constructor parameters

All parameters are keyword-only.

| Parameter | Type | Default | Notes |
| --- | --- | --- | --- |
| `container_client` | `azure.storage.blob.ContainerClient` | *required* | Must already exist — the lock never creates the container. |
| `lease_duration` | `int` | `60` | Seconds. Must be `15`–`60` (finite) or `-1` (infinite). Any other value raises `ValueError`. |
| `blob_prefix` | `str` | `"thread-locks/"` | Prefix grouping lock blobs inside the container. |
| `auto_renew` | `bool` | `True` | Start a per-instance daemon thread that renews every active lease at `lease_duration / 3` intervals. See below. |
| `guard_checkpoint_writes` | `bool` | `False` | Opt in to hand each run an ownership guard so a guard-aware checkpoint saver rejects writes after this lock has **detected** loss. Not fencing. See [Opt-in write guard](#opt-in-write-guard-guard_checkpoint_writes). |

#### Lease renewal & the `auto_renew` trade-off

With `auto_renew=True` (the default) a background daemon thread renews every
active lease at `lease_duration / 3` intervals until `close()` (or process exit),
so execution time is **not** bounded by `lease_duration`.

With `auto_renew=False` a finite lease silently expires mid-execution once
`lease_duration` seconds elapse, letting another instance acquire the same lock —
which allows concurrent writes to single-writer checkpointers. Construction
therefore emits a `UserWarning` when `auto_renew=False` and `lease_duration` is
finite. `auto_renew` is ignored for `lease_duration=-1` (infinite leases are not
renewable).

| `lease_duration` | Crash recovery | Long runs (>60 s) |
| --- | --- | --- |
| Finite (`15`–`60`), `auto_renew=True` | Lease auto-expires on the service if the host crashes → another instance recovers. | Safe — renewal extends the lease. |
| Finite, `auto_renew=False` | Same crash recovery. | **Unsafe** — lease expires mid-run (emits `UserWarning`). |
| Infinite (`-1`) | No auto-recovery — an operator must **break** the lease manually after a host crash. | Safe — never expires. |

#### Opt-in write guard (`guard_checkpoint_writes`)

A Blob lease conditions the lock **marker**, not the checkpoint blobs, so a stale
owner's checkpoint write can still be accepted (see the
[production guide](production-guide.md#opt-in-guard-for-blob-checkpoint-writes-790)).
With `guard_checkpoint_writes=True` the lock returns, per acquisition, a guard bound
to the original owner token. `AzureBlobCheckpointSaver` checks it before every blob
upload and raises `ThreadLeaseLostError` once the lock has *detected* loss (one
definitive renewal failure or three consecutive transient ones, a released or closed
lock, or the key re-acquired under a newer token).
It does not infer expiry from the clock, so it needs automatic renewal on a finite
lease to notice a lapsed lease; with `auto_renew=False` or `lease_duration=-1`
construction emits a `UserWarning`. **This reduces writes after detected loss. It is
not fencing.** Pair it with `AzureBlobCheckpointSaver(require_ownership_guard=True)`
to fail closed on writes that carry no guard.

#### Example: managed identity

```python
from azure.identity import DefaultAzureCredential
from azure.storage.blob import ContainerClient

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.locks import AzureBlobLeaseThreadLock

# The container must already exist; create it once in infra/deploy code.
container = ContainerClient(
    account_url="https://<account>.blob.core.windows.net",
    container_name="thread-locks",
    credential=DefaultAzureCredential(),
)

lock = AzureBlobLeaseThreadLock(
    container_client=container,
    lease_duration=60,  # finite + auto_renew keeps long runs safe
    auto_renew=True,
)

app = LangGraphApp(thread_lock=lock)
```

Required RBAC on the container (or storage account): **Storage Blob Data
Contributor** — the identity must read, write (create the marker blob), and manage
leases.

#### Production checklist

- [ ] Set `AZFUNC_LANGGRAPH_LOCK_BACKEND=distributed` (or pass `thread_lock=`
      explicitly) on **any** multi-instance plan (Flex Consumption, Elastic Premium).
- [ ] Provision the lock container ahead of time — the lock never creates it.
- [ ] Grant the app identity **Storage Blob Data Contributor** on the container.
- [ ] Choose `lease_duration`: keep the default `60` with `auto_renew=True` for
      most workloads; use `-1` (infinite) only if you have an operational runbook
      to break stale leases after a host crash.
- [ ] Monitor for `Failed to renew Azure Blob lease` warnings — they mean a lease
      was dropped and another instance may now acquire the lock.

---

## Streaming guarantees & failure modes

The streaming endpoints (`POST /api/graphs/{name}/stream` and the platform
`POST /api/threads/{thread_id}/runs/stream`) are **buffered** Server-Sent Events:
the graph is fully executed and every event accumulated before the response is
returned. They are *not* incremental — the client receives the whole event log at
once.

| Guarantee | Value |
| --- | --- |
| Content-Type | `text/event-stream` |
| Headers | `Cache-Control: no-cache`, `X-Accel-Buffering: no`. No `Content-Location` is set on Platform or native streams (the Platform router has no GET run resource to point at). |
| Buffer limit | `max_stream_response_bytes` (see [configuration](configuration.md)) |
| Terminal event | Always an `event: end` frame, on both success and failure |

### Overflow & error behavior

The handler tracks cumulative buffered data-frame bytes against
`max_stream_response_bytes`. If appending the next data event would exceed the
cap, it stops the graph and **injects** a terminal error rather than truncating
silently. Exactly one bounded terminal error frame plus the `end` frame may
exceed the data cap as a fixed allowance, so a graph failure near the limit
keeps its `stream processing failed` error instead of becoming an overflow:

```text
event: error
data: {"error": "stream response exceeded max buffered size (<N> bytes)"}

event: end
```

The response still returns **HTTP 200** with `Content-Type: text/event-stream` —
the error is delivered *in-band* as an SSE `event: error`. Even though the body is
fully buffered before it is returned, HTTP 200 is an intentional contract choice: a
client always receives a well-formed SSE log and must inspect the events (not the
HTTP status) to detect failure. The same in-band pattern
applies when the graph itself raises: an `event: error` (`"stream processing
failed"`) followed by `event: end`. In all overflow/error cases the thread run
lock is released with `status="error"`.

!!! note "Need true incremental streaming?"
    The buffered model bounds memory and guarantees a well-formed event log, but
    it defeats token-by-token streaming. Use `StreamingLangGraphApp` from the
    `streaming` extra for incremental delivery; it yields frames through the
    app-wide FastAPI/ASGI transport (`azurefunctions-extensions-http-fastapi`,
    runtime 4.34.1+). The ASGI model cannot be mixed with classic
    `LangGraphApp` routes in the same function app, so deploy the streaming
    surface separately when both contracts are required.

    `StreamingLangGraphApp` validates checkpoint configuration before creating
    the ASGI streaming response. Graphs backed by an official LangGraph
    checkpoint saver require `config.configurable.thread_id` for both invoke
    and stream requests; a missing ID returns a sanitized HTTP 400 and no graph
    code runs. Graphs without a checkpointer remain threadless by default.

    Every accepted true-stream response includes `X-Request-ID`. If the graph
    fails after headers are committed or exceeds `max_stream_events`, the
    sanitized in-band `event: error` frame repeats that same value as
    `request_id`, matching the run observer's `run_id`.

---

## RunCreate field → status mapping

The LangGraph Platform-compatible endpoints (`/threads/{thread_id}/runs[/stream|/wait]`)
accept a `RunCreate` body. Not every field is supported in this release; the table
below maps common causes to response codes.

| Cause | Status | Enforced in |
| --- | --- | --- |
| `interrupt_before` set | **501** | `platform/_common.py` preflight |
| `interrupt_after` set | **501** | `platform/_common.py` preflight |
| `webhook` set | **501** | `platform/_common.py` preflight |
| `on_completion` set | **501** | `platform/_common.py` preflight |
| `after_seconds` set (delayed runs) | **501** | `platform/_common.py` preflight |
| `if_not_exists` set | **501** | `platform/_common.py` preflight |
| `checkpoint_id` set (resumption) | **501** | `platform/_common.py` preflight |
| `command` set (command resumption) | **501** | `platform/_common.py` preflight |
| `feedback_keys` set | **501** | `platform/_common.py` preflight |
| `multitask_strategy` other than `"reject"` | **501** | `platform/_common.py` preflight |
| `stream_mode` list with more than one element | **501** | `platform/_runs.py` (multi-stream-mode not supported) |
| Malformed body / schema validation failure | **422** | `platform/_runs.py` validation |
| `thread_id` supplied on a threadless run | **422** | `platform/_runs.py` validation |
| Thread already has an in-flight run (concurrent run) | **409** | `platform/_runs.py` (`try_acquire_run_lock`) |
| Unknown `thread_id` | **404** | `platform/_runs.py` |
| Graph execution raised | **500** | `platform/_runs.py` |

501 responses carry a `{"detail": "... is not supported in this release."}` body
so clients can distinguish "unsupported feature" from "bad request". Concurrent
runs are rejected because `multitask_strategy=reject` is the only supported
strategy — one in-flight run per thread.

[protocol]: https://docs.python.org/3/library/typing.html#typing.Protocol
