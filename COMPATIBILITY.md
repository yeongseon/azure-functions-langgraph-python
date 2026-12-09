# Compatibility Policy

## LangGraph Version Support

| Package | Supported Versions | Notes |
|---|---|---|
| `langgraph` | `>=1.0,<2.0` | Runtime dependency. CI certifies both ends of the supported window on a rolling basis: the `langgraph-min` lane pins the minimum supported 1.x release (1.0.0), and the `langgraph-latest` lane pins the latest certified 1.2.x. The coverage-gated matrix (Python 3.11 to 3.14) resolves the newest compatible 1.x by default. |
| `langchain-core` | `>=0.3.67,<2.0` | Runtime dependency imported directly (`_json.py`, `checkpointers/azure_blob.py`). The floor equals what `langgraph` 1.0.0 already requires transitively (`langgraph-prebuilt` -> `langchain-core>=0.3.67`); the ceiling matches `langgraph`'s own `<2`. The `minimum-dependencies` CI job pins the floor exactly. |
| `langgraph-sdk` | `>=0.2.2,<0.5` | Platform compat layer mirrors this SDK version's REST API shapes. The floor tracks the minimum supported `langgraph` (1.0.0 -> `langgraph-sdk 0.2.2`); the ceiling was lifted to `<0.5` once `langgraph` core 1.2.9+ moved to `langgraph-sdk >=0.4.2,<0.5`. The 0.4.x wire surface is certified identical to 0.3.x (issue #368 spike + `langgraph-latest` lane, #421). |
| `pydantic` | `>=2.7.4,<3.0` | Required for request/response models. |
| `azure-functions` | `>=1.21.0,<2.0.0` on Python 3.11 to 3.12; `>=1.21.0,<3.0.0` on Python 3.13 to 3.14 | Azure Functions Python v2 programming model. The 2.x path is compatibility-tested in the wheel matrix and, for the **native routes only**, ran green in the optional real-Azure `certify_2x` lane on Flex Consumption with Python 3.13 on 2026-11-05 ([run 41959779590](https://github.com/yeongseon/azure-functions-langgraph-python/actions/runs/41959779590); candidate wheel 0.12.2 built from the ref, `azure-functions>=2,<3` forced into the payload; 7 live assertions: health, invoke, buffered stream, malformed-request shapes, keyless function-key refusal, deployed SDK line). Not certified on 2.x: Platform routes, true streaming and the two-app lock tier. The lane is optional (not a release gate) and is evidence for that run only (#350, #768). |

### Rolling minimum-version window

This package tracks a **rolling window** of supported LangGraph releases rather
than freezing a single pinned version. The window has two ends, both enforced in
CI (`.github/workflows/ci-test.yml`):

- **Minimum**: the lowest LangGraph release the package promises to run on. The
  `langgraph-min` lane pins `langgraph==1.0.0` (which resolves `langgraph-sdk
  0.2.2`) and runs the suite against it.
- **Latest certified**: the newest LangGraph line proven compatible. The
  `langgraph-latest` lane pins `langgraph>=1.2.9,<2` + `langgraph-sdk>=0.4.2,<0.5`.

As the ecosystem moves, the minimum is advanced deliberately (tied to this
package's own version milestones) and the latest-certified lane is bumped to the
newest proven LangGraph line. The default, coverage-gated test matrix resolves
the newest compatible release automatically, so a regression in the latest line
is caught by the gate, not silently shipped.

## Platform Compatibility Layer

### Retained experimental scope

Retain the finite compatibility layer below, without expanding it toward full
Platform parity. It gives existing SDK clients assistant discovery, thread
metadata, blocking runs and state inspection over this adapter. The SDK example
and real SDK client tests exercise those workflows; this establishes useful
repository-local consumers, not external adoption statistics. No endpoint is
removed or deprecated by this assessment, so no public migration is required.

Native `LangGraphApp()` works with `platform_compat=False` (the default): it
requires neither a Platform thread registry nor Azure Table, Durable or broker
infrastructure. Platform-specific models, route translation and compatibility
lanes are retained to prevent silent SDK drift; unsupported mirroring remains
explicitly bounded by the matrix rather than becoming implementation promises.

| Maintained workflow | Executable evidence | Observable boundary |
| --- | --- | --- |
| Discover registered assistants | `TestSdkAssistants` in `tests/test_sdk_compat.py` | Registered snapshots, unknown ID 404; no runtime assistant mutation |
| Create/update/search/delete thread metadata | `TestSdkThreads` in the same file | 404 on missing records; filters are client-side; deletion does not delete checkpoints |
| Threaded wait and multi-turn state | `TestSdkRuns.test_wait`, `test_multi_turn` | Blocking result and thread ownership; contention 409 |
| Buffered SDK stream | `test_stream`, `test_stream_multi_turn` | Meaningful graph data after completion, not incremental token delivery |
| Threadless wait/stream | `test_wait_threadless`, `test_stream_threadless` | Clone capability required; no thread-store accumulation |
| State read/update/history | `test_get_state_after_run`, `test_update_state`, `test_get_history` | Unbound thread 409; graph capability required |
| Unsupported controls/filters | Manifest-parametrized tests in `tests/test_sdk_compat.py` | Explicit 501 rather than silently claiming support |
| Authentication/ownership | `tests/test_authorization_boundaries.py`, `tests/test_async_authorization_boundaries.py` | Denied callers cannot invoke or mutate another thread |

These client tests use the actual supported SDK with an in-process HTTP
transport and graph/storage fixtures. They prove request/response integration,
not real Azure networking, storage or cross-instance execution. The existing
release certification remains separate. Prefer native routes for new clients
that do not need SDK shapes. Any future removal requires a staged documented
migration and contract-based breaking classification, not an incidental cleanup.

The `platform/` subpackage mirrors the LangGraph Platform REST API as understood by `langgraph-sdk >=0.2.2,<0.5`. This means:

1. **Response shapes**: JSON response structures match what `langgraph-sdk` expects. Platform wait, buffered stream, state, and history responses serialize LangChain messages as flat message objects (for example, `{"type": "human", "content": "..."}`), including nested messages and tool-call fields. Platform responses reject `NaN` and infinities instead of emitting non-standard JSON. Required fields, types, nesting, and representative message bytes are tested via contract tests. Native response serialization is unchanged.

2. **Route paths**: URL patterns match the SDK's expected endpoints (e.g., `/assistants/search`, `/threads/{thread_id}/runs/wait`).

3. **Error format**: Error responses use `{"detail": "..."}` format matching the SDK's error parsing.

4. **SSE event format**: Streaming responses use the same SSE event structure (metadata -> data -> end events).

## SDK Feature Support Matrix

This matrix is derived directly from `platform/_common.py` (`_UNSUPPORTED_FIELDS`,
`_UNSUPPORTED_THREAD_FILTER_FIELDS`, `_preflight_run_create`) and the per-route
handlers under `platform/_assistants.py`, `platform/_threads.py`, and
`platform/_runs.py`. Anything marked **501** is rejected explicitly so callers
get a clear failure rather than silent drift.

### Assistants

| SDK call | Support | Notes |
|---|---|---|
| `assistants.search` | ✅ Full | Filters by `graph_id` (exact) and `name` (case-insensitive substring) over registered graphs. |
| `assistants.get` | ✅ Full | Returns `_registration_to_assistant` snapshot for the registered graph. |
| `assistants.count` | ✅ Full | Same filter semantics as `search`. |
| `assistants.create` / `update` / `delete` / `set_latest` | ❌ Not exposed | Assistants are derived from in-process `register()` calls; no runtime mutation. |
| `metadata` filter on `search`/`count` | ⚠️ Partial | Absent, `null`, or `{}` means no metadata filtering. A non-empty object requires an exact match for every key/value pair; registered assistants have `metadata=None`, so it returns `[]` / `0`. Other filters and search pagination still apply. |

**Migration note (#944):** Previously, sending `metadata={}` directly to
`POST /assistants/search` or `POST /assistants/count` returned `[]` or `0`.
It now returns or counts all assistants that pass the other filters (search
still applies `offset`/`limit`; count remains the total before pagination).
Absent or `null` metadata remains unrestricted; non-empty filters still match
nothing, including a key whose requested value is `null`, since the key is absent.
No new error status or mutable assistant metadata registry is introduced.
This is partial, experimental SDK compatibility, not LangGraph Platform parity.

### Threads (CRUD)

| SDK call | Support | Notes |
|---|---|---|
| `threads.create` | ✅ Full | `metadata` accepted; `ttl` dropped (`extra="ignore"`) with a warning (see the unknown-field note under Runs). |
| `threads.get` | ✅ Full | |
| `threads.update` | ✅ Full | Only `metadata` updates, matching SDK `PATCH` shape. The request's keys are merged into the current metadata; with the bundled stores the merge is atomic, so the keys of every patch that succeeds survive concurrent patches of other keys (a custom `ThreadStore` without `merge_metadata` keeps the earlier read-merge-write and can lose a concurrent writer's new keys). |
| `threads.delete` | ✅ Full | Deletes only the `ThreadStore` record (metadata, status, lock state). Checkpoints are **not** deleted; they follow the checkpointer's own separate lifecycle and retention policy (see #54). To also remove checkpoint data, call the checkpointer's own deletion helper explicitly, e.g. `AzureBlobCheckpointSaver.delete_thread(thread_id)` (or `delete_checkpoints_before` / `delete_old_checkpoints` for partial retention; see the "Checkpoint retention" section in `docs/production-guide.md`). |
| `threads.search` | ⚠️ Partial | See "Search/count limits" below. |
| `threads.count` | ⚠️ Partial | See "Search/count limits" below. |

#### Search/count limits

- **Unsupported request fields** → `501`: `values`, `ids`, `sort_by`, `sort_order`, `select`, `extract` (`_common.py:_UNSUPPORTED_THREAD_FILTER_FIELDS`).
- **Metadata filtering** is **client-side** for both `InMemoryThreadStore` and `AzureTableThreadStore`, where all candidate rows are fetched and filtered in-process (`_metadata_matches`). Plan accordingly for high-cardinality metadata or large thread tables.
- **Sort order** is fixed at `created_at desc`; no SDK-side override.

### Runs

| SDK call | Support | Notes |
|---|---|---|
| `runs.wait` (threaded) | ✅ Full | Buffered result; thread bound to assistant on first run. |
| `runs.wait` (threadless via `runs/wait`) | ⚠️ Partial | Requires the graph to satisfy `CloneableGraph` so the checkpointer can be disabled per call; otherwise `501` (`_runs.py:388-394`). `thread_id` in `config.configurable` is rejected with `422`. |
| `runs.stream` (threaded + threadless) | ⚠️ Partial | **Buffered SSE**, not token-level streaming (see [streaming behavior](docs/adapter-reference.md#streaming-behavior)). Multi-`stream_mode` lists with more than one element → `501` (`_runs.py:188-192, 463-467`). Streaming requires the graph to implement `StreamableGraph` → `501` otherwise (`_runs.py:215-219, 498-502`). |
| `runs.create` (fire-and-forget) | ❌ Not exposed | Only `wait` and `stream` variants are available. |
| `runs.get` / `list` / `cancel` / `delete` / `join` / `join_stream` | ❌ Not exposed | No async run registry yet. |

#### `RunCreate` field support

Derived from `_preflight_run_create()` in `platform/_common.py`.

| Field | Behavior |
|---|---|
| `assistant_id` | ✅ Required |
| `input` | ✅ Supported |
| `metadata` | ✅ Stored on the thread |
| `config` (incl. `configurable`) | ✅ Forwarded to the graph; `thread_id` is overridden to the route's `{thread_id}` for safety |
| `context` | ✅ Forwarded |
| `stream_mode` (single string, or 1-element list) | ✅ Supported |
| `multitask_strategy` | ⚠️ Only `reject` (default). Any other value → `501` |
| `interrupt_before` | ❌ `501` |
| `interrupt_after` | ❌ `501` |
| `webhook` | ❌ `501` |
| `checkpoint_id` (in `RunCreate`) | ❌ `501` (resumption from a specific checkpoint not yet implemented) |
| `command` | ❌ `501` (resume-with-command not yet implemented) |
| `on_completion` | ❌ `501` |
| `after_seconds` | ❌ `501` |
| `if_not_exists` | ❌ `501` |
| `feedback_keys` | ❌ `501` |
| Other unknown fields | Dropped (`extra="ignore"`) but logged + a `UserWarning` is emitted; set `AZFUNC_LANGGRAPH_PLATFORM_STRICT=1` to reject with `400` instead |

> **Why explicit 501 rather than silent drop?** Concurrent runs on the same
> thread are rejected with `409` (`multitask_strategy=reject`). Other
> unsupported features must surface immediately so SDK callers do not silently
> lose semantics (see `_preflight_run_create()`).
>
> **Unknown (undeclared) fields: warn by default, opt-in strict.** Fields that
> are neither declared nor in the `501` list are still dropped by
> `extra="ignore"` (so a newer SDK client never 422s an older server), but the
> route layer now logs a warning and emits a `UserWarning` so the drift is
> observable. Set the `AZFUNC_LANGGRAPH_PLATFORM_STRICT` environment variable
> (to any value other than empty/`0`/`false`/`no`) to reject unknown fields with
> a `400` instead. This applies to all platform-compat request models
> (assistants, threads, runs); the default remains "ignore" and is unchanged
> for native invoke/stream endpoints.

### State

| SDK call | Support | Notes |
|---|---|---|
| `threads.get_state` | ✅ Full | Maps the LangGraph `StateSnapshot` to the SDK `ThreadState` shape via `_snapshot_to_thread_state`. |
| `threads.update_state` | ✅ Full | Requires the graph to satisfy `UpdatableStateGraph`. |
| `threads.get_history` | ✅ Full | Requires `StateHistoryGraph`. Filtering by `metadata`, `before`, `checkpoint`, and `limit` is supported. |

### Durable async run lifecycle (experimental, non-SDK)

Independent of the Platform-compat SDK layer, `LangGraphApp(async_runs="durable")`
adds a Durable Functions-backed async run control plane (`durable` extra). These
are **native** routes, not `langgraph-sdk` calls:

| Route | Support | Notes |
|---|---|---|
| `POST /api/graphs/{name}/runs` | ✅ | Starts a Durable orchestration; returns `202` with `run_id` + `pending`. Unknown graph → `404`; oversized/invalid body → `400`. |
| `GET /api/runs/{run_id}` | ✅ | Normalized status (`pending`/`running`/`success`/`error`/`cancelled`). Unknown id → `404`. |
| `POST /api/runs/{run_id}/cancel` | ✅ | Requests termination of the orchestration: `202` `cancel_requested` while the run is in flight (poll `GET` for the outcome), `200` with the real status for a finished run, `404` unknown, sanitized `502` on a backend failure. It does not stop a running Activity. |

Graph user code runs only in a Durable **activity**, never the orchestrator, so
replay determinism holds. Durable history does **not** replace LangGraph
checkpoints. See [Durable async run lifecycle](docs/adapter-reference.md#durable-async-run-lifecycle-experimental) and
[`examples/durable_async_agent/`](examples/durable_async_agent/).

### Webhooks, cron, store

| Area | Support |
|---|---|
| Webhooks (`webhook` field, `runs.create_webhook`, etc.) | ❌ Not implemented |
| Cron / scheduled runs | ❌ Not implemented |
| Long-term `Store` API (`/store/items`) | ❌ Not implemented; use a checkpointer for thread-scoped state |

## When you should use LangGraph Platform instead

For an application that requires the following capabilities through
`langgraph-sdk`, **prefer LangGraph Platform** (or another host implementing those
SDK contracts). These limits describe this adapter's experimental
Platform-compatible surface; native HTTP routes have a separate feature set.

- True token-level streaming on the **Platform-compatible** endpoints (vs. buffered SSE); note the native `StreamingLangGraphApp` does offer true incremental SSE, but only on its native `/api/graphs/{name}/stream` route, not the Platform-compatible surface
- `interrupt_before` / `interrupt_after` flows
- Webhook callbacks on run completion
- SDK `RunCreate.checkpoint_id` or `RunCreate.command` for resumption
- `multitask_strategy` other than `reject` (interrupt, rollback, enqueue)
- Asynchronous run lifecycle (`runs.create` + `runs.get`/`cancel`/`join`)
- Cron / scheduled runs
- The long-term `Store` API

Native `/invoke` and `/stream` support `command.resume` with an enabled
checkpointer and the original authorized thread. See
[resuming interrupts](docs/usage.md#resuming-interrupts). That native contract does
not add support for the SDK's `RunCreate.command` field.

## Breaking Changes Policy

- Compatibility breaks with the mirrored SDK version are treated as **planned release work**, not incidental fixes.
- Before breaking a contract, the change must be documented in the CHANGELOG with migration guidance.
- Contract tests in `tests/test_sdk_contracts.py` serve as the automated verification gate.

## Version Testing

CI tests include:
- Unit tests with mock graphs (`tests/test_platform_routes.py`)
- SDK integration tests with real `langgraph-sdk` client via `httpx.MockTransport` (`tests/test_sdk_compat.py`)
- Contract shape tests (`tests/test_sdk_contracts.py`)

## Optional checkpoint backends

For the optional `openapi` companion range (`>=0.30,<1`), tested release
resolutions, emitted-document limitations and the incompatible-release response
policy, see the [OpenAPI companion compatibility policy](docs/adapter-reference.md#openapi-companion-compatibility-policy).

| Extra | Dependency | Python | Notes |
|---|---|---|---|
| `postgres` | `langgraph-checkpoint-postgres>=3.0,<4` | 3.11+ | Production DB checkpoint backend |
| `sqlite` | `langgraph-checkpoint-sqlite>=3.0,<4` | 3.11+ | Local development |
| `cosmos` | `langgraph-checkpoint-cosmosdb>=0.2.0,<0.5` | 3.11+ | Azure-native checkpoint backend. The legacy helper is deprecated; configure credentials at process startup and construct upstream `CosmosDBSaver` directly. See the adapter reference. |
