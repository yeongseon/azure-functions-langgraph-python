# DESIGN.md

## Design Principles

1. **Thin Adapter, Not a Framework**: We wrap LangGraph, not replace it. All graph logic stays in LangGraph.
2. **Zero Boilerplate**: `register()` + `function_app` is the entire API surface.
3. **LangGraph Conventions First**: Input/output contracts follow LangGraph's patterns (messages, config, stream_mode).
4. **Azure Functions Native**: Use the v2 programming model directly, no intermediate web framework.
5. **Checkpointer Agnostic**: Users bring their own checkpointer; we pass config through.

## Stability policy

This project follows a **rolling 0.x** development model: core adapter APIs aim
for backward compatibility across minor releases while newer surfaces may still
evolve. The canonical **per-surface stability table** (Stable / Beta /
Experimental) lives near the top of [`README.md`](README.md) and is the single
source of truth. The package-level `Development Status :: 4 - Beta` classifier
in `pyproject.toml` is a coarse label only; it does not promise that every
surface is Beta. Each surface keeps its own Stable / Beta / Experimental rating.

## Architecture

### Core adapter and deployment extensions

The core path is `LangGraphApp` → `register()` → `function_app`, with a
LangGraph checkpointer attached at compile time when graph state is needed.
`ThreadLock` is the writer-exclusion protocol; the default `InProcessThreadLock`
is **single-process only**, including when one Azure instance has multiple
workers. Checkpoint backends and thread locking remain **Beta** under the
README stability policy, not Stable merely because the core uses them.

Distributed topology is a separate decision: the shipped Blob lease lock is a
low-cost option, not a mandatory backend. Platform `ThreadStore` CAS maintains
thread metadata/run ownership and is not acquired by native or trigger runs.
Mixed surfaces must share the distributed lock configuration and graph/thread
keys. Durable is an opt-in execution/polling lifecycle; Service Bus sessions
are sender-configured ordering within one queue/subscription. Neither is a
universal single-writer workaround. The
[production guide](docs/production-guide.md#distributed-deployment) owns wiring,
guards, lease lifetime, cancellation and recovery guidance.

```mermaid
flowchart TB
    subgraph App ["App / Core"]
        UC["User Code\nStateGraph → compile()"] --> REG["LangGraphApp.register(graph)"]
        REG --> FA["Azure FunctionApp"]
    end

    subgraph Native ["Native Routes"]
        FA --> INV["POST /graphs/{name}/invoke"]
        FA --> STR["POST /graphs/{name}/stream"]
        FA --> GST["GET /graphs/{name}/threads/{id}/state"]
        FA --> HLT["GET /health"]
    end

    subgraph Platform ["Platform-Compatible Routes (platform_compat=True, subset shown)"]
        FA --> AST["POST /assistants/search"]
        FA --> THR["POST /threads (CRUD, search)"]
        FA --> RUN["POST /threads/{id}/runs/wait"]
        FA --> RUNS["POST /threads/{id}/runs/stream"]
        FA --> TLR["POST /runs/wait (threadless)"]
        FA --> TLS["POST /runs/stream (threadless)"]
        FA --> UST["POST /threads/{id}/state"]
        FA --> HST["POST /threads/{id}/history"]
    end

    subgraph Storage ["Persistent Storage (optional)"]
        CKP["Checkpoint Store\n(AzureBlobCheckpointSaver)"]
        THS["Thread Store\n(AzureTableThreadStore)"]
    end
```

## Upstream API compatibility design

**Implementation target, not a shipped support claim.** Current baseline:
`a38defa` (2026-12-04). The [compatibility matrix](docs/upstream-compatibility.md)
records execution evidence separately from this design. The product owns the
HTTP hosting boundary, not graph construction, agent loops, tools or memory.

| User operation | Adapter decision | Owner |
| --- | --- | --- |
| Register Graph API, Functional API, LangChain agent or Deep Agents graph | Reuse protocol-based `register(graph, name)`; no framework-specific wrapper or mandatory new dependency. | [Agent parity](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1165), [Deep Agents parity](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1166) |
| Invoke/stream with runtime context | Opt-in server-owned factory per registration; forward the original typed object as `context`. | [Runtime context](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1162) |
| Stream multiple modes and subgraphs | Extend the existing stream contract; preserve upstream event type, namespace, message chunks and ordering. | [Stream options](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1163) |
| Stream Functional API or resume an interrupt | Same input/command admission as invoke; keep legacy dictionary mode and explicit `native_json=True`. | [Stream inputs](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1164) |
| Typed interrupts and multiple pending approvals | Verify ID-to-answer mapping and response-schema preservation on capable upstream versions; classify any wire change before implementation. | [Interrupt parity](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1114) |
| `stream_events(version="v3")` | Separate capability and wire-contract decision after the existing stream path is correct; do not alias to v2 or expose an unstable Python iterator object as JSON. | [Streaming parity](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1116), [Minimum-version evidence](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1160) |
| Checkpointers, Store and graph-internal control flow | Use the supplied compiled graph unchanged. Verify original storage/provider and parallel/subgraph behavior. No new Store abstraction. | [Memory parity](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1113), [Parallel parity](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1117) |

### Request-to-execution contract

Keep the existing routes, authorization, request limits, execution ownership and
response envelopes. Extend `contracts.py` and `_native_json.py` for request
admission and OpenAPI metadata, and reuse `_execution_plan.py` for capability
checks and input/keyword preparation. Classic handlers and the ASGI streaming
adapter consume the same normalized request semantics, while each retains its
own transport, lock and cancellation lifecycle.

1. Parse and validate body, graph name, thread identity, finite JSON, size/depth
   limits and allowed config fields. Preserve distinction between absent input,
   explicit null, false and zero. A resume uses exactly the existing external
   `command.resume` envelope, an enabled checkpointer and the same authorized
   thread. Node-internal Command, Send, reducers and retry logic stay upstream.
2. Authorize using the existing transport policy. The proposed optional
   `context_factory` receives the existing `AuthorizationContext` in classic
   routes or `StreamingAuthorizationContext` in ASGI routes; these describe
   the request and target, not an authenticated principal. Resolve once after
   authorization and before execution/lock acquisition. Synchronous routes
   require a synchronous factory; async routes may await a factory. The factory
   is responsible for trusted identity, tenant validation and typed dependencies;
   do not serialize its result or permit arbitrary client context or kwargs.
   Omit the context keyword if no factory is registered. Fail safely before graph
    execution on unsupported capability or factory failure.
    Pre-lock resolution means a later lock-contention rejection can follow a
    successful factory call; “never for rejected requests” applies to admission
    before the factory, not later lock/transport failures. Factories must be
    side-effect-free with respect to checkpoint state and must not assume lock
    ownership. Upstream LangGraph places context in its internal runtime config
    received by checkpointers. Preserve that upstream behavior, trust supplied
    savers, and distinguish in-process visibility from serialized checkpoint data;
    see the [verified persistence boundary](docs/configuration.md#runtime-context-and-checkpoints).
3. Pass validated input or upstream `Command(resume=...)`, allowed config, and
   only explicitly supported optional kwargs to the selected graph method.
   For stream, the default remains a single mode; an explicit nonempty list and
   optional `subgraphs` are forwarded only when supported. Keep version 1 and version 2 negotiation
   and distinguish unsupported versions from runtime errors; do not raise the
   dependency floor simply to satisfy a newly selected upstream example.
4. Delegate execution to the graph exactly once. Preserve the existing ownership
   guard, authorization, cleanup, output limits, error sanitization and streaming
   cancellation contracts. Preserve legacy wire shapes; normalize Python
   tuples/messages/structured interrupts to JSON without discarding meaning.
   Buffered SSE is still buffered; true HTTP streaming must deliver before
   completion. Do not silently convert streaming to invoke.
5. Treat unsupported HTTP features explicitly. Native historical state/replay,
   external state update, arbitrary config/callbacks, checkpoint selection and
   full v3 projections are not current promises. Assess secure bounded exposure
   only against a demonstrated user requirement. Graph-internal use of these
   LangGraph facilities is a separate concern.

### Acceptance and scope control

Before implementing, compare the proposed change with the upstream API and the
actual current source, including negative cases and the supported dependency
floor. A second review must challenge missing upstream behavior, security and
unnecessary abstractions before accepting a public contract. A green test suite
alone is not sufficient. Reuse the seven existing official scenarios and the
shared runner; add one focused LangChain and one Deep Agents adoption probe
only for those uncovered entrypoints. Do not add nine standalone sample apps.
Compare direct and hosted outputs, tool/state behavior, interrupt identity and
stream events on identical dependencies, inputs and equivalent isolated state.
Report handler, installed-wheel Core Tools and authorized real-Azure evidence
separately; label substitutions, skips, unavailable credentials and unsupported
versions. Preserve the 95% coverage floor and all existing release/security gates.

Prefer modifications to existing contracts, helpers, fixtures and documentation.
Remove redundant custom examples after equivalent verified replacements;
retain safety regressions and internal CI fixtures. Existing Platform, Durable
and Service Bus contracts remain independently supported at their declared tiers;
no new execution engine, generic kwargs bridge, CLI or separate agent package.

Upstream references: [LangGraph streaming](https://docs.langchain.com/oss/python/langgraph/streaming),
[event streaming](https://docs.langchain.com/oss/python/langgraph/event-streaming),
[interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts),
[Functional API](https://docs.langchain.com/oss/python/langgraph/functional-api),
[LangChain runtime](https://docs.langchain.com/oss/python/langchain/runtime),
[agents](https://docs.langchain.com/oss/python/langchain/agents), and
[Deep Agents quickstart](https://docs.langchain.com/oss/python/deepagents/quickstart).

## Key Decisions

### 1. Compiled graphs as intended input
Registration checks the `InvocableGraph` or `AsyncInvocableGraph` protocol. Structural registration alone does not establish full execution compatibility. In practice, users call `.compile()` before registering because compiled graphs carry configured checkpointers and validated graph structure. The library does not import or check for `CompiledStateGraph` directly.

### 2. Classic SSE is buffered; true streaming is a separate experimental app
`LangGraphApp` registers classic `HttpRequest`/`HttpResponse` routes, so its
`/stream` endpoints collect every event and return one `text/event-stream`
response after the run completes. This is a property of the classic model, not
an Azure Functions platform limitation. `max_stream_response_bytes` only caps
the in-memory buffer.

True incremental streaming is shipped as the separate **experimental**
`StreamingLangGraphApp` (`streaming.py`, `streaming` extra,
`azurefunctions-extensions-http-fastapi`, runtime 4.34.1+). It switches the
whole function app to the FastAPI/ASGI model, so it cannot be mixed with
`LangGraphApp` routes in one app. See
[Streaming](#streaming-buffered-sse-and-true-streaming).

### 3. Thread ID in request body config (native routes)
For native routes (`/graphs/{name}/invoke`, etc.), `thread_id` is passed in `config.configurable.thread_id`, not as a URL path parameter. This keeps the native API surface minimal and compatible with LangGraph's client patterns. Platform-compatible routes use path parameters (`/threads/{thread_id}/...`) to match the LangGraph Platform REST API.

### 4. No mandatory Durable Functions dependency
The default adapter remains HTTP-first with no Durable dependency. The shipped
experimental `async_runs="durable"` opt-in adds long-running execution and
polling via the `durable` extra, not global thread serialization. Graphs execute
inside activities, never orchestrators; checkpoints and writer exclusion remain
separate responsibilities.

### 5. Per-graph auth override (v0.2)
Each graph registration can override the app-level `auth_level`. This enables mixed-auth deployments where public-facing graphs use `ANONYMOUS` while admin graphs require `FUNCTION` keys. The override is stored per-registration and applied at route creation time to that graph's **native** routes only. Platform and Durable routes are shared by every graph and use the app-level `auth_level`; building an app whose graph is *stricter* than the app level while those routes are enabled raises `ValueError` rather than silently bypassing the graph's key (see `docs/security.md`).

### 6. State endpoint via StatefulGraph protocol (v0.2)
Graphs that implement `get_state(config)` (i.e., graphs compiled with a checkpointer) expose a `GET /graphs/{name}/threads/{thread_id}/state` endpoint. This uses a new `StatefulGraph` protocol added to `protocols.py`, keeping the protocol-based design consistent.

### 7. Azure Blob Storage checkpointer (v0.4)

**Context**: LangGraph's built-in `MemorySaver` loses state on process restart. Azure Functions are stateless, meaning each invocation may run on a different instance. Users need durable checkpoint persistence.

**Decision**: Implement `AzureBlobCheckpointSaver` as an optional extra (`azure-functions-langgraph[azure-blob]`). Each checkpoint is stored as a hierarchy of blobs: `{thread_id}/{checkpoint_ns}/{checkpoint_id}/checkpoint.bin`, with separate blobs for channel values and pending writes. A `latest.json` hint blob accelerates lookups.

**Consequences**: Checkpoint data survives restarts and scales across instances. Blob Storage provides high throughput and automatic geo-replication. The `azure-storage-blob` dependency is optional: import fails with a helpful message if not installed.

**Non-goals**: Concurrent-writer conflict resolution (single-writer assumed).
Sync I/O and optional native async Blob I/O are supported.

**⚠️ Concurrency constraint**: The checkpointer assumes a single writer per
thread. The write order (durable dirty hint → values → metadata → checkpoint
commit marker → clean hint) supports crash recovery under that assumption, not concurrent-write conflict
resolution. Use a distributed `ThreadLock` for shared writers, or an explicitly
single-writer topology. Platform Table CAS covers Platform operations only;
queueing alone does not serialize a thread. See the
[deployment decision table](docs/production-guide.md#distributed-deployment).

Only version-1 clean hints are trusted for direct latest reads. Dirty, legacy,
missing, malformed or dangling hints trigger an authoritative marker scan.
Readers never clear dirty intent: a paused writer could still commit after the
scan. The next successful writer reconciles and publishes a clean monotonic
pointer. Failed dirty-intent persistence prevents checkpoint uploads; marker
failure leaves the prior committed checkpoint visible. Orphan collection skips
untrusted publication, including its per-orphan recheck. This adds one dirty
upload per write and scans during recovery, not on every healthy read (pending
write listing remains necessary). Legacy writers must be drained before rollout;
mixed old/new writers do not provide this recovery guarantee. Arbitrary external
rollback of a valid clean pointer is not detectable by the bounded fast path.

### 8. Azure Table Storage thread store (v0.4)

**Context**: `InMemoryThreadStore` loses thread metadata on restart. Thread lifecycle (create, search, count, delete) needs to persist across Azure Functions instances.

**Decision**: Implement `AzureTableThreadStore` as an optional extra (`azure-functions-langgraph[azure-table]`). Single-partition design (`PartitionKey="thread"`) with client-side filtering for metadata subset matching and status filters.

**Consequences**: Thread records persist across restarts. Table Storage is low-cost and low-latency for key-value lookups. Client-side filtering works well for <100K threads; at scale, the single partition may become a bottleneck.

**Non-goals**: Server-side metadata querying (Azure Table OData filters don't support nested JSON), multi-partition sharding.

**Scale envelope**: The single-partition design works well for up to ~100K threads. At that scale:
- Azure Table Storage throughput limit of ~2,000 entities/sec per partition applies.
- Client-side metadata filtering for `search()` and `count()` becomes progressively expensive as all entities must be scanned.
- The ~100K envelope is **not** an interactive-search guarantee, and memory scales per concurrent scan beyond the worker baseline and native allocations; measure process RSS on the target instance size.
- Consider migrating to a multi-partition design, Azure Cosmos DB, or a dedicated database when approaching these limits.

#### Scale findings and alternatives evaluated (#767)

Target workload for the current design: low thread counts (thousands), searches that carry a selective `status`, and `get`/`create`/`update` by `thread_id` (point operations are unaffected).

Operational guidance:
- Keep `limit`/`offset` pagination cheap by narrowing with `status` where possible.
- Avoid unfiltered high-frequency `count()` on large tables.
- Measure on your own storage account before relying on search latency at more than a few thousand threads. Detailed benchmark measurements and reproduction scripts are recorded in issue #767.

Bounded alternatives evaluated (no production change, public `ThreadStore` semantics unchanged):

| Option | Effect | Cost / risk |
|---|---|---|
| Server-side `status` filter | Already used; reduces reads to the status share | None |
| Promote selected metadata keys to Table properties and filter server-side | Would cut reads for those keys | Schema/write-path change, migration of existing rows, only for pre-declared keys; changes what is queryable |
| Time-ordered index partition per status (`RowKey` = inverted `created_at` + thread id) | Newest-first search without metadata filter can stop after `offset + limit` rows | Second write per create/status change without cross-partition atomicity; migration; does not help `count()` or metadata filters |
| Per-status counters | `count(status=...)` without scan | Contention on counter rows; drift on partial failures |
| Multi-partition sharding | Spreads per-partition throughput | Every search must fan out; does not reduce scan work |

### 9. Threadless runs (v0.4)

**Context**: The LangGraph SDK supports `runs.wait(None, ...)` and `runs.stream(None, ...)` for fire-and-forget executions that don't need a persistent thread.

**Decision**: Add `POST /runs/wait` and `POST /runs/stream` endpoints. These clone the registered graph with `checkpointer=None`, producing a stateless execution. Client-supplied `thread_id` in config is rejected with 422 to prevent semantic confusion.

**Consequences**: SDK clients can run graphs without pre-creating threads. No checkpoint is saved, so the execution is truly ephemeral. The thread store is not modified by threadless runs.

**Non-goals**: Persisting threadless run results, associating threadless runs with thread records.

### 10. Protocol-based capability detection (v0.4)

**Context**: v0.4 adds `update_state()` and `get_state_history()` endpoints, but not all graphs support these operations.

**Decision**: Add `UpdatableStateGraph` and `StateHistoryGraph` protocols to `protocols.py`, each with `@runtime_checkable`. Route handlers use `isinstance()` checks to return 409 when a graph doesn't support the operation.

**Consequences**: Graceful degradation: graphs without these capabilities still work for all other endpoints. New protocols follow the same pattern as existing `StatefulGraph` and `StreamableGraph`.

### 11. Ecosystem responsibility boundaries

**Context**: The Azure Functions Python DX Toolkit has grown to multiple packages with overlapping capabilities.

**Decision**: Establish clear responsibility boundaries:
- `azure-functions-langgraph` owns LangGraph runtime exposure (graph deployment, invoke, stream, threads, runs, state)
- `azure-functions-validation-python` owns request/response validation and serialization
- `azure-functions-openapi-python` owns API documentation (OpenAPI spec generation, Swagger UI)

**Consequences**: OpenAPI support is delegated to the dedicated `azure-functions-openapi-python` package. A bridge module (`azure_functions_langgraph.openapi`) allows users to register LangGraph endpoints with the external openapi package.

**Non-goals**: Absorbing validation or documentation concerns into this package.

### 13. Auth level default

**Context**: Review flagged that `LangGraphApp` defaulting to `ANONYMOUS` creates a security risk when users copy example code into Azure without changing auth settings. The official Azure Functions Python `FunctionApp` class defaults to `FUNCTION`.

**Decision**: `LangGraphApp` defaults to `AuthLevel.FUNCTION`. Passing `auth_level=ANONYMOUS` is an explicit opt-in that emits an unconditional `UserWarning`, so an accidental anonymous surface is loud in test/CI output. All examples set `auth_level` explicitly.

**Consequences**: Deployed endpoints require a function key out of the box, matching the official Azure Functions `FunctionApp` default and closing the copy-paste-into-Azure security gap. The health surfaces are gated separately (`GET /api/health` liveness is `ANONYMOUS` by default and exposes only `{"status": "ok"}`; `GET /api/health/details` inherits `auth_level`, so the graph inventory is protected by default).

**Non-goals**: Environment-dependent defaults (surprising behavior), `DeprecationWarning` emission (ignored by default, creates noise without protection).

### 14. Retain bounded Blob lease renewal (0.13 evaluation, #697)

**Decision:** Keep `AzureBlobLeaseThreadLock`, its default 60-second finite lease
with `auto_renew=True`, and the existing `ThreadLock.acquire` / owner-token
`release` protocol unchanged. Retain the renewal daemon and bounded worker pool;
do not replace them with a fixed lease or an infinite default in 0.13.

**Evidence:** Evaluated against `ef72421` (2026-10-25), including the fixes for
#384 (retry transient renewal failures and retain lost local ownership), #387
(isolate slow renewals with bounded concurrency), and #642 (release acquisitions
that cross terminal close). Controlled two-instance tests in
`tests/test_blob_lease_evaluation.py` advance service time through 180 seconds:
healthy renewal excludes a contender; expiration without renewal, or after
renewal failure, admits a second owner while the first graph can still write.
An acquisition wait timeout is not an execution deadline, and cancelling a
running synchronous worker cannot stop it. Failed close recovers through finite
expiry but leaves an infinite lease requiring operator intervention.

**Alternatives evaluated:**

| Alternative | Benefit | Safety / operational cost | Outcome |
| --- | --- | --- | --- |
| Retain / streamline bounded renewal | No extra service; supports work longer than 60 seconds; finite crash recovery | Best effort under network loss; worker threads cannot be forcibly stopped; no checkpoint write fence | Retain existing implementation, no speculative concurrency rewrite |
| Fixed finite lease for explicitly bounded work | Removes renewal bookkeeping | Must enforce a deadline including graph, tools, checkpoint I/O and cleanup, cancel and join all work before expiry, and atomically reject stale writes at storage; not provided by the current protocol/checkpointer | Existing explicit opt-out only, not a safe automatic migration |
| Non-expiring lease (`-1`) | Removes renewal and natural-expiry overlap | A crash strands ownership; break/release must follow verified worker quiescence or write fencing; operational recovery is mandatory | Existing opt-in only, not the default |

Azure permits finite leases of 15 to 60 seconds or an infinite lease. Its lease
protects the **marker blob**, not the separate checkpoint blobs. The opaque
release token protects owner bookkeeping, not checkpoint writes. Neither
renewal, opt-out, nor infinite leases automatically fence in-flight writes;
manual breaks and premature `close()` can also admit a new owner. Checking a
lease before writing is not an atomic write fence. An HTTP response timeout
(including the Functions 230-second limit) does not terminate graph execution.

**Consequences / migration:** No runtime, dependency, protocol, default or version
change; no migration is required. This evaluation adds tests and operating
guidance, not a stronger mutual-exclusion guarantee. Removing automatic renewal
would require evidence of enforced cancellation **and** storage-side fencing
before changing the default, plus explicit migration/release documentation.
Do not present the retained lock as partition-proof or as real-Azure
certification. Worker count is bounded, but hung SDK calls can exhaust that
pool; queued submissions are not an admission-bounded queue. The tick wait
timeout does not cancel network I/O. Keep SDK timeouts/retries bounded and
drain graph work before closing the lock.

See the [production lease lifecycle and recovery guidance](docs/production-guide.md#blob-lease-safety-and-recovery)
and the authoritative [Azure lease semantics](https://learn.microsoft.com/en-us/rest/api/storageservices/lease-blob)
and [Functions HTTP limits](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-http-webhook-trigger#limits).

### 15. Blob stale-writer decision record (#765)

**Status: decided. Storage-level fencing is deferred, not rejected.** This section records the evidence, the property worth protecting, what was decided and what would change the decision. An earlier and much larger candidate (a per-thread manifest with attempt-isolated payloads) was reviewed for eight rounds and never reached a complete, implementable design. Its full text is kept only in this pull request's history, at [commit `ca57aaf`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/ca57aaf0dd59fbeadc59b0c956867c6c10c9069e/DESIGN.md); it is **not** an accepted design.

**Evidence (real Azure, 3 of 3 runs, 2026-11-05).** A throwaway probe, kept outside the repository, ran `AzureBlobLeaseThreadLock(lease_duration=15, auto_renew=False)` for two owners on separate instances over one lock container. A took the lock and wrote a checkpoint, A's lease lapsed, B polled `acquire()` until it succeeded (15.3 s, 15.3 s and 15.4 s) and wrote under the same parent, and then the stale owner A acted:

| Stale owner A's action | Result (identical in all 3 runs) |
|---|---|
| lease renew | 409 `LeaseIdMismatchWithLeaseOperation` |
| upload to the marker blob with its old lease id | 412 `LeaseIdMismatchWithBlobOperation` |
| `AzureBlobCheckpointSaver.put()` | **accepted** (62 to 67 ms) |

Afterwards both branches existed under the same parent and `latest.json` pointed at the stale writer's checkpoint. The service rejected every lease-conditional write the stale owner made, but the saver's uploads are unconditional (`overwrite=True`), so the lease never reaches them. The probe drove the lock and the saver directly with synthetic, deliberately ordered checkpoint ids. It is one controlled interleaving per run: not a measured production incidence rate, and not Azurite evidence. Fake-backed tests that pin the same behavior are in `tests/test_lease_loss_characterization.py`; the operating envelope is in `docs/production-guide.md`.

**What is and is not established.** Established: a stale owner's checkpoint write is accepted and can become the default head, because the lease does not condition checkpoint uploads. Not established: how often this happens in production. While renewal succeeds (nominally every `lease_duration / 3`, 60 s by default), a long graph does not expire the lease by itself. Exposure needs renewal to be interrupted (host suspension, repeated failure, an explicit break or close), another owner to take over, and the old execution to keep running. The renewal interval is nominal, not a detection deadline, and nothing stops the running graph, because a Python thread cannot be killed. A fork is not corruption by itself, since LangGraph supports branching from history; the defect is a stale branch becoming the default resume lineage.

**The property worth enforcing.** After B acquires ownership, operations carrying A's previous ownership identity cannot change the default resume checkpoint, its referenced state or its pending writes; authorized historical branching stays allowed. This does not require preventing every stale byte, or an atomic transaction over all checkpoint and write blobs.

**Decision.**

1. Keep lease renewal (#697). Make no single-writer claim for the Blob backends beyond exclusion while ownership holds; the documented residual risk stands.
2. Defer a storage-level fence. No design reviewed so far enforces the property at bounded cost without a new indexed storage protocol (migration, reclamation, retry and deletion semantics), and each review of the manifest candidate found interactions it did not specify.
3. Re-scope #790 to a bounded mitigation: an opt-in guard, bound to the original lock token, that rejects Blob writes after the lock has detected loss (`ThreadLeaseLostError`, deliberately not `StaleCheckpointWriterError`). It reduces writes after detected loss and is **not** fencing: detection lags, and a check can pass just before an upload. It adds no storage format, migration, reclamation or backend, and never retries graph or tool execution.
4. For shared production state that must not be written by an overlapping owner, prefer an existing transactional backend (the PostgreSQL integration; Cosmos DB is also available, but its helper path is deprecated for credential handling) over a larger Blob protocol. A transactional saver prevents partial writes; it does not by itself reject a logically stale graph. Applications that need the property above must verify backend-specific fencing or prevent takeover until old workers have stopped.

**The guard (#790), as implemented.** An optional lock capability (`OwnershipGuardProvider`) returns a guard bound to the original lock token; `AzureBlobLeaseThreadLock(guard_checkpoint_writes=True)` implements it, and `ThreadLock.acquire`/`release` and the opaque token are unchanged. One shared helper hands the guard to the graph under the private key `__pregel_azfunc_ownership_guard` in `config["configurable"]` at every boundary that acquires the lock and then runs the graph or mutates thread state (native handlers, Platform runs and thread updates, true streaming, the Durable activity, the Service Bus trigger). The `__pregel_` prefix makes LangGraph strip the key from `debug` and `checkpoints` stream payloads. The helper also removes any client-supplied value at the top level and under `configurable` (LangGraph moves unknown top-level keys into `configurable`), and the key is never persisted (`get_checkpoint_metadata` skips `__` keys). The saver checks the guard immediately before every blob upload, including pending writes. The adapter checks it once more when a run completes normally (not on cancellation, client disconnect or an event or byte cap), so a run that ended after detected loss is not reported as a success; a failed run is not proof of a stale write and does not roll anything back. A missing, released or superseded token is rejected as well as a lost one, and the saver never looks up "the current owner of this thread", which could hand a stale owner the new owner's identity.

Decisions that are easy to get wrong:

- *Detection is local state only.* The lock reports `lost` (a definitive renewal failure, or three consecutive failures), `released` (released or closed) and `superseded` (the key was re-acquired under a newer token). It deliberately does not infer expiry from the clock: the renewal timestamp is recorded by the local renewal coordinator, not by the service, and an abandoned (timed-out) renewal never records a late success, so elapsed time can prove neither expiry nor its absence. A frozen host, a starved renewal thread, `auto_renew=False` and infinite leases can leave loss undetected.
- *The check is lock-free.* `acquire()` holds the lock's mutex across a service call in two race branches, so a check that took it could block an event-loop thread behind another caller's round trip.
- *`update_state` needs a scoped binding.* LangGraph rebuilds the config for `as_node="__copy__"` from the stored checkpoint (in 1.0.0, 1.1.4 and 1.2.20), and writes pending `PUSH` writes (and, in 1.0.0 and 1.1.4, the INPUT path) through the config the saver returned; neither carries the guard. The Platform handler therefore binds the guard in a `ContextVar` around exactly that synchronous call, and the saver resolves a bound guard before the one in the config. A direct `update_state` outside the adapter relies on the config alone, which `require_ownership_guard=True` makes visible.
- *Checks sit at the upload call sites,* not inside the upload helper, so the helper keeps its signature.
- *`require_ownership_guard=True` fails closed* (`reason="missing"`), which also rejects Service Bus `session_exclusive=True` runs: no lock, hence no guard.

Tests keep an unguarded characterization of the stale write (`tests/test_lease_loss_characterization.py`) and add a guarded companion that reproduces the residual check-then-upload window (`tests/test_lease_loss_guarded.py`). `delete_thread()` and `adelete_thread()` stay unsafe against active writers (they delete the whole thread prefix with no lease condition) and need quiesced maintenance; the retention helpers keep their existing behavior. Operator guidance is in the [production guide](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/docs/production-guide.md#opt-in-guard-for-blob-checkpoint-writes-790).

**Detection.** The lock logs a warning when it marks a lease lost (`locks/azure_blob.py`) and, with the guard enabled, normally once per guard (one per run) when the guard rejects an operation. Alert on both and correlate them with run-lifecycle telemetry. Treat a match as suspected overlap, not proven corruption.

**Candidates considered and not adopted.**

- *A per-thread manifest in the leased marker blob with attempt-isolated payloads* (the earlier version of this section). It could enforce the property, but it is an unbounded indexed storage protocol: it needs a legacy bootstrap, cross-attempt references, two-phase reclamation, a retention floor and a fence handoff at every lock-owning boundary. Two interactions stayed unspecified. First, a `put_writes()` batch can reach the saver before its own checkpoint commits, because LangGraph schedules the two independently except in durability `"exit"` (read in `langgraph/pregel/_loop.py` of 1.0.0, 1.1.4 and 1.2.20). Second, a legacy-layout `delete_thread()`, which deletes everything under `threads/{thread}/`, can race the manifest bootstrap. Not adopted.
- *The whole thread record inside the leased blob.* The leanest design that would be a genuine storage fence: every mutation is one lease-and-ETag-conditioned replacement, so there is no separate payload publication, no cross-blob reference and no online legacy bootstrap. The cost is whole-record rewrites and a bounded history and state size, with no measurement of whether that is usable. Worth investigating only for explicitly bounded workloads, on fresh storage (legacy data would stay in the existing saver and be imported offline).
- *An epoch-conditional commit, or a fence in the `ThreadLock` protocol itself.* Not designed beyond a sketch; not pursued.

**When to revisit.** Revisit storage fencing when there is a concrete requirement for the property above and a reason the existing backends cannot meet it. Evidence that would favor the bounded whole-record design: measured serialized thread sizes and history, acceptable whole-record latency and cost, and passing lease-conditioned save, pending-write and delete tests on real Azure, including ambiguous responses and LangGraph's real background scheduling. Evidence that would favor a manifest design: a complete protocol with deterministic fault tests for every interaction above, real-Azure proof of conditional publication, measured growth and reclamation, cutover and rollback proof, and a named maintainer for it. A production incident raises urgency, not confidence in an incomplete design.

**Not covered.** Neither a fence nor a guard stops a stale graph from running or from causing side effects outside the checkpoint store (tool calls, external APIs); at most it limits what reaches the checkpoint store.

Reproduction: the probe is a small script that runs `AzureBlobLeaseThreadLock` and the real saver against a temporary container. It is intentionally not part of the repository; its core and sanitized output are in the description of pull request #791.

## Module Structure

Navigational overview; see [`docs/architecture.md`](docs/architecture.md) for
the per-module responsibilities and import edges.

```
src/azure_functions_langgraph/
├── __init__.py              # Lazy public re-exports, __version__
├── app.py                   # LangGraphApp, route registration, metadata
├── streaming.py             # StreamingLangGraphApp (experimental true streaming)
├── streaming_authorization.py  # Opt-in RUN authorization for the ASGI transport
├── _stream_response.py      # Deferred stream ownership for ASGI responses
├── _handlers.py             # Native route handlers (invoke, stream, state; sync and async)
├── _execution_plan.py       # Transport-neutral request-to-execution planning shared by native and streaming adapters
├── _topology.py             # Immutable hosting-topology plan and build-time validation (auth, lock, store, checkpointer)
├── _validation.py           # Transport-agnostic request validators
├── _json.py                 # JSON serialization of graph output (langchain-core messages)
├── _run_authorization.py    # Fail-closed policy evaluation at the native run boundary
├── _readiness.py            # Bounded execution of readiness callbacks
├── _metadata.py, _endpoint.py  # Cross-package metadata / endpoint namespaces
├── authorization.py         # ThreadAuthorizer protocol, AuthorizationContext/Action
├── contracts.py             # Pydantic request/response models + metadata dataclasses
├── protocols.py             # Protocol interfaces (LangGraphLike, StatefulGraph, etc.)
├── observability.py         # RunObserver contract and logging observer
├── observability_otel.py    # Optional OpenTelemetry RunObserver (otel extra)
├── openapi.py               # Bridge to azure-functions-openapi (openapi extra)
├── py.typed                 # PEP 561 marker
├── locks/                   # ThreadLock protocol, in-process and Azure Blob lease locks, ownership guard, storage-identity lock scope (_scope.py)
├── durable/                 # Optional Durable async-run control plane (durable extra)
├── triggers/                # Service Bus trigger adapter
├── platform/                # LangGraph Platform API compatibility layer (v0.3+)
│   ├── contracts.py         # Platform API Pydantic models (Thread, Run, Assistant, etc.)
│   ├── routes.py            # Route registration
│   ├── _assistants.py, _threads.py, _runs.py  # Route handlers by resource
│   ├── _common.py           # Shared handler helpers (graph-aware authorize, app-level auth reuse)
│   ├── _serialization.py    # SDK wire-shape JSON encoding (flat messages, no NaN/Infinity)
│   ├── _store_renewal.py    # Platform run-lock renewal
│   ├── stores.py            # ThreadStore protocol + InMemoryThreadStore
│   └── _sse.py              # SSE event formatting
├── checkpointers/           # Checkpoint storage and DX helpers
│   ├── azure_blob.py        # AzureBlobCheckpointSaver (azure-blob extra)
│   └── postgres.py, sqlite.py, cosmos.py  # Helpers over optional LangGraph checkpoint packages
└── stores/                  # Persistent thread storage (v0.4+)
    ├── azure_table.py       # AzureTableThreadStore (azure-table extra)
    └── _errors.py, _table_json.py  # Run-lock errors, versioned Table JSON helpers
```

## Testing Strategy

Authorization assurance distinguishes host-level keys from per-principal resource
policy. See [the security threat model](docs/security.md#current-route-boundaries)
for the exact callback surfaces, including native RUN enforcement (#687/#722). Negative tests
exercise registered handlers with real checkpoint state; they do not implement
identity verification or claim host-key enforcement under local Core Tools.

- Unit tests use `FakeCompiledGraph` and `FakeStatefulGraph` mock objects
- SDK compatibility tests use real `langgraph_sdk.SyncLangGraphClient` via `httpx.MockTransport`
- Integration tests use real `StateGraph` compiled graphs with `MemorySaver` and mocked Azure backends
- Persistent storage integration tests verify end-to-end flows with restart simulation
- No real LLM calls in any tests
- Extensive unit, SDK compatibility, and integration suite; coverage tracked in CI (see `pyproject.toml` for the current gate).
- Coverage threshold enforced at 95% (`fail_under = 95`)


## Streaming: buffered SSE and true streaming

Two transports exist; they are not interchangeable and cannot share a function app.

- **Classic (`LangGraphApp`): buffered.** The native `POST /api/graphs/{name}/stream`
  and the Platform-compatible `POST /threads/{id}/runs/stream` and `POST /runs/stream`
  collect graph chunks during execution and return them as SSE events *after the run
  completes*. This is the contract of the classic `HttpRequest`/`HttpResponse` model
  (a handler returns one fully formed response), not an Azure platform limitation.
  `max_stream_response_bytes` is a safety cap on that buffer; it does not enable
  incremental delivery.
- **`StreamingLangGraphApp`: experimental true streaming.** Uses
  `azurefunctions-extensions-http-fastapi` (Azure Functions runtime **4.34.1+**,
  `streaming` extra) and an async generator to flush native SSE frames as the graph
  produces them. That extension switches the **entire function app** to the
  FastAPI/ASGI model, so it cannot be mixed with classic `LangGraphApp` routes. The
  real-Azure e2e certification measures first-frame arrival before completion; see
  `COMPATIBILITY.md` for what is and is not certified.

The classic buffered contract stays unchanged for existing users; choosing true
streaming is an explicit app-level choice. Background on the original design
questions is tracked in [issue #378](https://github.com/yeongseon/azure-functions-langgraph-python/issues/378).

## Sources

- [Azure Functions Python developer reference](https://learn.microsoft.com/en-us/azure/azure-functions/functions-reference-python)
- [Azure Functions HTTP trigger](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-http-webhook-trigger)
- [Supported languages in Azure Functions](https://learn.microsoft.com/en-us/azure/azure-functions/supported-languages)
- [Azure Blob Storage documentation](https://learn.microsoft.com/en-us/azure/storage/blobs/)
- [Azure Table Storage documentation](https://learn.microsoft.com/en-us/azure/storage/tables/)
- [LangGraph documentation](https://langchain-ai.github.io/langgraph/)

## See Also

- [azure-functions-validation-python: Architecture](https://github.com/yeongseon/azure-functions-validation-python): Request/response validation pipeline
- [azure-functions-openapi-python: Architecture](https://github.com/yeongseon/azure-functions-openapi-python): OpenAPI spec generation
- [azure-functions-logging-python: Architecture](https://github.com/yeongseon/azure-functions-logging-python): Structured logging with contextvars
- [azure-functions-doctor-python: Architecture](https://github.com/yeongseon/azure-functions-doctor-python): Pre-deploy diagnostic CLI
- [azure-functions-scaffold-python: Architecture](https://github.com/yeongseon/azure-functions-scaffold-python): Project scaffolding CLI
