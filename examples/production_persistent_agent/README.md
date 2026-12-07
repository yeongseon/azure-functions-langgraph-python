# Production Persistent Agent (Azure OpenAI + Blob checkpointer)

**The persistence capstone of the adoption learning path.** It composes a real
Azure OpenAI chat agent, per-`thread_id` memory and durable Azure storage into one
production-oriented Azure Functions app. It has **no tool-calling loop**; the tool
step lives in the `tool_calling_agent` graph of [`azure_openai_agent`](../azure_openai_agent/#tool-calling-tool_calling_agent), which has no checkpointer.

| Step | Example | What it adds |
| --- | --- | --- |
| 1 | [`azure_openai_agent`](../azure_openai_agent/) | A **real** Azure OpenAI chat agent (API-key or Managed Identity auth). |
| 2 | [`conversation_agent` graph](../azure_openai_agent/#conversation-memory-conversation_agent) | **State across requests** via a checkpointer keyed by `thread_id`. |
| 3 | [Managed Identity storage](#settings-variants) *(a settings variant of this example)* | Azure-native **durable** storage + Managed Identity wiring. |
| **Capstone** | **`production_persistent_agent`** *(this example)* | A **real agent whose memory survives restarts and scale-out**, on Azure Blob, with Managed Identity in prod and Azurite locally. |

The result: a genuine Azure OpenAI agent that **remembers each conversation
across process restarts and across Function instances**, because its state lives
in Azure Blob Storage rather than in memory.

> **Settings variants, not separate apps.** Blob + Table with a connection
> string, Managed Identity, SQLite, Postgres and Cosmos DB are all selected by
> app settings of this one Function App (see [Settings variants](#settings-variants)).
> `AGENT_MODEL_MODE=fake` removes the LLM and its credentials only. Blob and Table
> need Azurite or an account, Postgres needs a database and Cosmos DB needs an
> account; only SQLite needs no service. **Verification:** only the default Blob path
> is covered by the Azure-verified reference tests. The Managed Identity, SQLite,
> Postgres and Cosmos DB variants have offline startup tests only, with no real
> Functions host or Azure verification.

## Architecture at a glance

```text
HTTP request  (POST /api/graphs/production_persistent_agent/invoke)
  + config.configurable.thread_id
      -> LangGraphApp loads prior state for thread_id from Azure Blob
      -> chat node (Azure OpenAI sees the whole conversation)
      -> LangGraphApp checkpoints the new state back to Azure Blob
  -> HTTP response
```

`graph.py` is **normal LangGraph code** — a message-state `StateGraph` with one
Azure OpenAI chat node and a `build_graph()` factory. It is deliberately
checkpointer-agnostic. `function_app.py` owns all the wiring: it builds the Blob
`ContainerClient`, wraps it in `AzureBlobCheckpointSaver`, and compiles the graph
*with* that checkpointer. That separation is why the same graph can be
smoke-tested with no storage at all.

## Terminology: three different "state" layers

These are easy to conflate. This example uses **only the first**; the other two
are optional:

| Layer | What it stores | In this example |
| --- | --- | --- |
| **Checkpointer** (LangGraph `BaseCheckpointSaver`) | Per-`thread_id` **graph execution state** (the messages/channels). This is what gives the agent memory. | **`AzureBlobCheckpointSaver`** — the core of this example. |
| **Platform `ThreadStore`** (`AzureTableThreadStore`) | Thread **metadata** + run locks for the SDK-compatible Platform endpoints (`/threads`, `/runs`). Not the conversation itself. | **Optional**, behind `LANGGRAPH_ENABLE_PLATFORM=true`. |
| **LangGraph `BaseStore`** | Long-term, **cross-thread** memory (facts shared between conversations). | **Out of scope** — see [Out of scope](#out-of-scope). |

The key takeaway: **graph-state persistence does not require the Platform layer.**
The native `invoke`/`stream`/`state` endpoints persist per-thread memory using
the checkpointer alone.

## Prerequisites

- [Azure Functions Core Tools](https://learn.microsoft.com/azure/azure-functions/functions-run-local) v4+
- Python 3.11+
- [Docker](https://www.docker.com/) (for Azurite locally)
- *(Optional)* an **Azure OpenAI** resource with a chat deployment. Without one,
  the example runs against a deterministic fake model, so you can still observe
  persistence end-to-end with zero credentials.

## Run locally with Azurite

Start Azurite (only the Blob port `10000` is required for this example; expose
`10002` too if you enable the optional Platform/Table layer):

```bash
docker run -d --name azurite \
  -p 10000:10000 -p 10001:10001 -p 10002:10002 \
  mcr.microsoft.com/azure-storage/azurite
```

Then start the app:

```bash
cd examples/production_persistent_agent
cp local.settings.json.example local.settings.json
pip install -r requirements.txt
func start
```

`local.settings.json.example` explicitly ships `AGENT_MODEL_MODE=fake`,
`AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true` and
`LANGGRAPH_AUTO_CREATE_STORAGE=true`, so it runs hermetically against Azurite and
bootstraps the checkpoint container on first start. Fill in the `AZURE_OPENAI_*`
values and change the mode to `azure_openai` to use a real deployment (same
variables and auth paths as the
[`azure_openai_agent`](../azure_openai_agent/#configuration) example).

## Prove persistence in 6 steps

This is the whole point of the example. State is keyed by `thread_id`, so pass
one in `config.configurable.thread_id`:

**1. Start the host** (`func start`, as above).

**2. Tell the agent a fact on thread `demo-user`:**

```bash
curl -s -X POST http://localhost:7071/api/graphs/production_persistent_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "My name is Ada and I work on Azure Functions."}]},
       "config": {"configurable": {"thread_id": "demo-user"}}}'
```

**3. Ask it to recall — same `thread_id`:**

```bash
curl -s -X POST http://localhost:7071/api/graphs/production_persistent_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "What is my name and what do I work on?"}]},
       "config": {"configurable": {"thread_id": "demo-user"}}}'
```

With a real deployment the reply references *Ada* and *Azure Functions* — the
prior turn was loaded from Blob and fed to the model. (With the fake model the
recall text is canned, but the **state** is still round-tripped through Blob;
inspect it via step 5.)

**4. Restart the host** — stop `func start` (Ctrl-C) and run it again. This
throws away all in-process memory; only Azure Blob survives.

**5. Show the state survived the restart** — read it straight from the
checkpointer via the native state endpoint (no model call needed):

```bash
curl -s "http://localhost:7071/api/graphs/production_persistent_agent/threads/demo-user/state"
```

The returned `values.messages` still contains the *"My name is Ada…"* turn from
**before** the restart. Re-run step 3 and the agent still recalls the fact.

**6. Show cross-thread isolation** — a different `thread_id` starts empty:

```bash
curl -s "http://localhost:7071/api/graphs/production_persistent_agent/threads/someone-else/state"
```

`someone-else` has no memory of Ada — each `thread_id` is an isolated
conversation. That is the same mechanism you would use to separate users or
sessions in production.

> **Response envelope.** `invoke` returns `{"output": <graph result>}`. Because
> the graph uses LangGraph's `add_messages` state, each item in `messages` is a
> **serialized LangChain message** (`content`, `type`, `additional_kwargs`, …),
> not a bare `{"role", "content"}` pair. The state endpoint returns
> `{"values", "next", "metadata"}`.

## Settings variants

One Function App, several checkpointer/identity configurations. Pick one by app
settings; the graph, auth levels and routes do not change.

| Variant | Settings | Install |
| --- | --- | --- |
| **Blob** (default) | `AZURE_STORAGE_CONNECTION_STRING` (Azurite) | in `requirements.txt` |
| **Blob + Table**, connection string | add `LANGGRAPH_ENABLE_PLATFORM=true`, `LANGGRAPH_AUTO_CREATE_STORAGE=true` | in `requirements.txt` |
| **Managed Identity** (Blob, or Blob + Table) | `AZURE_STORAGE_BLOB_ACCOUNT_URL` (+ `AZURE_TABLE_ENDPOINT` with Platform) instead of the connection string | in `requirements.txt` |
| **SQLite** (local / single instance) | `LANGGRAPH_CHECKPOINT_BACKEND=sqlite`, `LANGGRAPH_SQLITE_PATH`, `LANGGRAPH_SQLITE_SETUP` | `azure-functions-langgraph[sqlite]` |
| **Postgres** | `LANGGRAPH_CHECKPOINT_BACKEND=postgres`, `LANGGRAPH_POSTGRES_CONNECTION_STRING`, `LANGGRAPH_POSTGRES_SETUP` | `azure-functions-langgraph[postgres]` |
| **Cosmos DB** | `LANGGRAPH_CHECKPOINT_BACKEND=cosmos`, `AZURE_COSMOS_ENDPOINT`, `COSMOS_KEY`, `LANGGRAPH_COSMOS_DATABASE`, `LANGGRAPH_COSMOS_CONTAINER` | `azure-functions-langgraph[cosmos]` |

The non-Blob variants are built by [`checkpoint_backends.py`](checkpoint_backends.py)
with the package's bundled factories. The Blob lease lock
(`LANGGRAPH_ENABLE_DISTRIBUTED_LOCK`) needs the Blob container, so a non-Blob backend
has **no distributed thread lock**: Postgres or Cosmos persistence alone is not
scale-out safety. Startup therefore **fails closed** unless you declare
`AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess` (single instance / local use); use the Blob
backend for scale-out.

**Common setup for every snippet below.** Work in `examples/production_persistent_agent`,
`cp local.settings.json.example local.settings.json`, and put each setting in its
`Values` block (exported shell variables are enough only for a bare `python` import,
not `func start`). Keep `"AGENT_MODEL_MODE": "fake"` for a credential-free model
(or follow the Azure OpenAI settings above), and pin the adapter like
`requirements.txt` does: `azure-functions-langgraph[<extra>]>=0.14.2,<0.15`.

### Blob + Table with a connection string (Azurite)

```json
"AZURE_STORAGE_CONNECTION_STRING": "UseDevelopmentStorage=true",
"LANGGRAPH_ENABLE_PLATFORM": "true",
"LANGGRAPH_AUTO_CREATE_STORAGE": "true"
```

Then use the SDK-compatible routes, e.g. `POST /api/threads/{id}/runs/wait` with
`"assistant_id": "production_persistent_agent"`.

### Managed Identity (Blob + Table)

```bash
az functionapp config appsettings set --name <function-app> --resource-group <rg> --settings \
  AZURE_STORAGE_BLOB_ACCOUNT_URL="https://<account>.blob.core.windows.net" \
  AZURE_TABLE_ENDPOINT="https://<account>.table.core.windows.net" \
  LANGGRAPH_ENABLE_PLATFORM=true
```

Grant `Storage Blob Data Contributor` and `Storage Table Data Contributor`. Do not
set `AZURE_STORAGE_CONNECTION_STRING`: a partial identity configuration (only one
of the two endpoints) is rejected at startup so a broken rollout cannot silently
re-enable secret-based auth. Details: [Deploy with Managed Identity](#deploy-to-azure-with-managed-identity).

Pre-create the container **and** the table (`AzureTableThreadStore` does not create
the table on first write; calls fail with `ResourceNotFoundError` if it is missing):

```bash
az storage container create --account-name <storage-account> --name langgraph-checkpoints --auth-mode login
az storage table create --account-name <storage-account> --name langgraphthreads --auth-mode login
```

Leave `LANGGRAPH_AUTO_CREATE_STORAGE` unset in production. Dated deployment and
cleanup evidence from earlier Managed Identity experiments is kept in the
[historical record](../../docs/production-backend-decision.md#historical-record-managed-identity-storage-migration-evidence-2026-11-27-utc).

### SQLite (local development only)

```bash
pip install "azure-functions-langgraph[sqlite]>=0.14.2,<0.15"
# local.settings.json Values: LANGGRAPH_CHECKPOINT_BACKEND=sqlite, LANGGRAPH_SQLITE_PATH,
# AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess, AGENT_MODEL_MODE=fake
export LANGGRAPH_CHECKPOINT_BACKEND=sqlite LANGGRAPH_SQLITE_PATH=./checkpoints.sqlite
export AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess AGENT_MODEL_MODE=fake
func start   # restart it: the same thread_id still sees its earlier turns
```

SQLite is a single-file, single-instance store: it does not coordinate writers
across instances (no multi-instance guarantee) and is not production guidance. Use
a private path on shared machines.

### Postgres

```bash
pip install "azure-functions-langgraph[postgres]>=0.14.2,<0.15"
export LANGGRAPH_CHECKPOINT_BACKEND=postgres AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess AGENT_MODEL_MODE=fake
export LANGGRAPH_POSTGRES_CONNECTION_STRING="postgresql://user:pass@host:5432/langgraph?sslmode=require"
# LANGGRAPH_POSTGRES_SETUP=false when migrations are managed out of band
```

The initial connection is bounded with `connect_timeout=3`; a missing or empty
connection string, or an unreachable database, fails startup with a message that
names the setting and never echoes credentials (see
[Storage and persistence settings](../../docs/troubleshooting.md#storage-and-persistence-settings)).
For Azure Database for PostgreSQL always append `?sslmode=require`.

### Cosmos DB (experimental)

```bash
pip install "azure-functions-langgraph[cosmos]>=0.14.2,<0.15"
export LANGGRAPH_CHECKPOINT_BACKEND=cosmos AZFUNC_LANGGRAPH_LOCK_BACKEND=inprocess AGENT_MODEL_MODE=fake
export AZURE_COSMOS_ENDPOINT="https://<account>.documents.azure.com:443/"
export COSMOS_KEY="<account-key>"   # an App Setting; never commit it
```

The database (`LANGGRAPH_COSMOS_DATABASE`, default `langgraph`) and container
(`LANGGRAPH_COSMOS_CONTAINER`, default `checkpoints`, partition key path
`/partition_key`) must exist. `COSMOS_KEY` is a wrapper-level convention: the helper
temporarily maps it to upstream `COSMOSDB_KEY`, emits a `DeprecationWarning`, and the
process-global credential is not isolated from unrelated threads.

## Multi-instance & concurrency in production

Durable state is necessary but not sufficient for horizontal scale-out. On
Consumption / Elastic Premium your app runs on **many instances**, so also mind:

- **Single-writer checkpointer.** `AzureBlobCheckpointSaver` is a single-writer
  store. Concurrent writes to the **same `thread_id`** from different instances
  can race. The default in-process per-thread lock does **not** coordinate
  across instances, so this example wires a distributed lock (below).
- **Distributed locking (wired by default).** `function_app.py` constructs an
  `AzureBlobLeaseThreadLock` (Azure Blob lease CAS, with background lease
  renewal) and passes it as `thread_lock=...`, reusing the **same** checkpoint
  container — its marker blobs live under a `thread-locks/` prefix, so no extra
  infrastructure is needed. The native endpoints therefore serialize per-
  `thread_id` writes across Function instances out of the box. Set
  `LANGGRAPH_ENABLE_DISTRIBUTED_LOCK=false` to fall back to the in-process lock
  for single-instance/local runs. Alternatively, route through Platform-
  compatible runs (`LANGGRAPH_ENABLE_PLATFORM=true`) with `AzureTableThreadStore`,
  which uses ETag-based atomic run locks. Set
  `AZFUNC_LANGGRAPH_LOCK_BACKEND=distributed` to fail-fast at startup if a
  distributed backend is ever not wired. See
  [README → Distributed thread locking](../../README.md#distributed-thread-locking-v06)
  and [`docs/production-guide.md`](../../docs/production-guide.md#distributed-thread-locking).
- **Functions timeout.** A graph run must finish inside the Functions execution
  timeout (Consumption default 5 min, max 10; Premium/Dedicated configurable).
  Long tool loops or slow model calls can hit it — budget accordingly.
- **This example uses buffered SSE.** Its `LangGraphApp` `/stream` endpoint returns
  **buffered** SSE: chunks are collected during the run and flushed *after* it
  completes. For native true incremental SSE, deploy a separate
  `StreamingLangGraphApp` with the `streaming` extra; the ASGI transport cannot
  be mixed with this example's classic routes in one function app. See
  [README → Streaming behavior](../../README.md#streaming-behavior).

## Storage scale envelope & retention

`AzureBlobCheckpointSaver` lists checkpoints via blob prefix scans, so cost and
latency grow with checkpoints-per-thread. Keep it bounded:

- **Comfortable:** < 100 checkpoints/thread, < 10K threads.
- **Retention helpers** — prune from a Timer-triggered Function:
  `saver.delete_old_checkpoints(thread_id=..., keep_last=50)` and, as a second
  pass, `saver.collect_orphaned_values(thread_id=..., dry_run=False)`.

Full details: [README → Scale envelope](../../README.md#scale-envelope) and
[README → Retention helpers](../../README.md#retention-helpers).

### When to switch backends

Blob is the right default for development and small-to-medium production. Reach
for a database checkpointer when you outgrow it — **don't duplicate; reuse the
existing DX helpers and examples**:

| Situation | Backend | Example |
| --- | --- | --- |
| Very high write QPS / existing Postgres infra | `create_postgres_checkpointer` | `LANGGRAPH_CHECKPOINT_BACKEND=postgres` ([settings variants](#settings-variants)) |
| Azure-native, globally distributed, serverless RU | `create_cosmos_checkpointer` | `LANGGRAPH_CHECKPOINT_BACKEND=cosmos` ([settings variants](#settings-variants)) |
| Local dev / single instance | `create_sqlite_checkpointer` | `LANGGRAPH_CHECKPOINT_BACKEND=sqlite` ([settings variants](#settings-variants)) |

See [README → DB checkpointer backends](../../README.md#db-checkpointer-backends).

## Checkpoint store security

Checkpoint blobs can restore **arbitrary Python types** via LangGraph's default
serializer — treat the store as part of your threat model. Restrict access with
RBAC / Managed Identity and private endpoints, and set
`LANGGRAPH_STRICT_MSGPACK=true` (an **app setting**, read at import time). See
[README → Checkpoint store security](../../README.md#checkpoint-store-security).

## Deploy to Azure with Managed Identity

Application code does not change between local and Azure — you switch from a
connection string to Managed Identity purely via app settings. This is the
recommended production wiring: **no secrets in App Settings.**

### 1. Enable a Managed Identity

```bash
az functionapp identity assign --name <function-app> --resource-group <rg>
```

### 2. Grant role assignments

```bash
PRINCIPAL_ID=$(az functionapp identity show -n <function-app> -g <rg> --query principalId -o tsv)
STORAGE_ID=$(az storage account show -n <storage-account> -g <rg> --query id -o tsv)

# Checkpointer (Blob) — always required
az role assignment create --role "Storage Blob Data Contributor" \
  --assignee "$PRINCIPAL_ID" --scope "$STORAGE_ID"

# Azure OpenAI — for the Entra ID auth path
OPENAI_ID=$(az cognitiveservices account show -n <openai-resource> -g <rg> --query id -o tsv)
az role assignment create --role "Cognitive Services OpenAI User" \
  --assignee "$PRINCIPAL_ID" --scope "$OPENAI_ID"

# Only if you enable the optional Platform/Table layer
az role assignment create --role "Storage Table Data Contributor" \
  --assignee "$PRINCIPAL_ID" --scope "$STORAGE_ID"
```

### 3. Pre-create the container (recommended)

```bash
az storage container create --account-name <storage-account> \
  --name langgraph-checkpoints --auth-mode login
```

Pre-creating avoids cold-start side effects and RBAC-propagation timing issues,
so you can leave `LANGGRAPH_AUTO_CREATE_STORAGE` **unset** in production.

### 4. Set App Settings (no secrets)

```bash
az functionapp config appsettings set --name <function-app> --resource-group <rg> --settings \
  AGENT_MODEL_MODE="azure_openai" \
  AZURE_STORAGE_BLOB_ACCOUNT_URL="https://<storage-account>.blob.core.windows.net" \
  LANGGRAPH_BLOB_CONTAINER="langgraph-checkpoints" \
  AZURE_OPENAI_ENDPOINT="https://<resource>.openai.azure.com/" \
  AZURE_OPENAI_DEPLOYMENT="<chat-deployment>" \
  AZURE_OPENAI_USE_ENTRA_ID="true"
```

Do **not** set `AZURE_STORAGE_CONNECTION_STRING` or `AZURE_OPENAI_API_KEY` in
production — presence of `AZURE_STORAGE_BLOB_ACCOUNT_URL` selects the Managed
Identity branch, and leaving the key unset selects the Entra ID auth path. RBAC
role assignments can take 1–5 minutes to propagate; a first-request
`403 Forbidden` usually just means you deployed too soon.

> **Production auth:** `LangGraphApp` defaults to `AuthLevel.FUNCTION`, so the
> deployed endpoints require a function key (`?code=<FUNCTION_KEY>` or the
> `x-functions-key` header).

> **Cost:** this example invokes a **billable** Azure OpenAI deployment — every
> request consumes tokens against your quota.

### Local dev against real Azure (instead of Azurite)

`DefaultAzureCredential` also picks up your `az login` session, so the exact
production wiring works from your workstation:

```bash
az login
export AZURE_STORAGE_BLOB_ACCOUNT_URL="https://<storage-account>.blob.core.windows.net"
unset AZURE_STORAGE_CONNECTION_STRING   # force the Managed Identity branch
func start
```

Your `az login` identity needs the same `Storage Blob Data Contributor` role.

## Optional: enable the Platform-compatible layer

Set `LANGGRAPH_ENABLE_PLATFORM=true` to also expose the SDK-compatible
`/threads`, `/runs`, and `/assistants` endpoints backed by an
`AzureTableThreadStore` (which additionally provides ETag-based **distributed run
locking**). This is off by default because the native endpoints already deliver
durable per-thread memory — enable it only if you use the `langgraph-sdk` client
or want SDK-compatible thread/run lifecycle management. In multi-instance
production, also set `AZFUNC_LANGGRAPH_THREAD_STORE=distributed`. The example
assigns `langgraph_app.thread_store` through the public setter before its final
`langgraph_app.function_app` access, where the configured Azure Table store is
validated before routes are built. See
[`platform_compat_sdk`](../platform_compat_sdk/). Platform mode with Managed
Identity needs **both** `AZURE_STORAGE_BLOB_ACCOUNT_URL` and `AZURE_TABLE_ENDPOINT`;
setting only one is rejected at startup rather than falling back to a connection string.

## CI / credential-free runs

CI explicitly sets `AGENT_MODEL_MODE=fake`; startup logs that safe-mode choice,
the fake is state-aware, and `langchain_openai` is never imported. Azure
deployment instructions set `azure_openai`, so this production example cannot
advertise live operation while silently faking. Omitted/invalid mode and
incomplete live settings fail before serving; live errors never downgrade. The automated test
(`tests/test_production_persistent_agent_example.py`) uses a deterministic fake
model and an Azurite-backed checkpointer to prove state **survives recreation of
the app/checkpointer object** against the same storage; it skips cleanly when
Azurite is unavailable.

**Migration:** existing deployments must add `AGENT_MODEL_MODE=azure_openai`.
Partial legacy Azure settings no longer trigger fake responses.

## Per-graph host authorization (snippet)

The app-wide `auth_level` is the default; each graph can override it. This is
host-level function-key authorization, **not** per-user or per-thread ownership
(a function key is a coarse shared secret; front the app with API Management or
App Service Authentication for user identity). Core Tools does not enforce
function keys locally, so key-denial checks must target a deployed host.

```python
import azure.functions as func
from azure_functions_langgraph import LangGraphApp

langgraph_app = LangGraphApp(
    auth_level=func.AuthLevel.FUNCTION,  # default for every graph endpoint
    health_auth_level=func.AuthLevel.FUNCTION,  # health is ANONYMOUS unless set
)
langgraph_app.register(
    graph=private_graph, name="private_agent", auth_level=func.AuthLevel.FUNCTION
)  # needs ?code=<key>
langgraph_app.register(
    graph=public_graph, name="public_agent", auth_level=func.AuthLevel.ANONYMOUS
)  # local demo only
```

Verify on a deployed host: `POST .../graphs/private_agent/invoke` returns `401`
without `?code=<FUNCTION_KEY>` and `200` with it; the anonymous graph returns
`200` without a key (remove it before production). The former `production_auth`
example was merged into this snippet.

## Out of scope

Intentionally excluded (kept simple, or belongs elsewhere):

- **RAG / Azure AI Search.**
- **Long-term cross-thread `BaseStore` memory** (facts shared across
  conversations) — this example persists per-`thread_id` graph state only.
- **True token streaming in this app** — use the separate `StreamingLangGraphApp`
  transport when incremental delivery is required.
- **Durable async run lifecycle** and **Service Bus trigger integration.**

## See also

- [README → Persistent storage](../../README.md#persistent-storage-v04) and
  [`docs/production-guide.md`](../../docs/production-guide.md) — narrative docs.
- [Troubleshooting → Storage and persistence settings](../../docs/troubleshooting.md#storage-and-persistence-settings) — verified startup and first-request storage failures.
