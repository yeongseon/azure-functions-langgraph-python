# Troubleshooting

Find the heading matching your symptom. For each issue, check the cause and
verification before applying the resolution. The detailed native-invocation and
storage walkthroughs below retain their recorded responses and evidence limits.

## Common issues

### Windows PowerShell: `Activate.ps1` cannot be loaded because running scripts is disabled

**Symptom:** `.venv\Scripts\Activate.ps1` fails with `running scripts is disabled on this system`.

**Cause:** The default Windows PowerShell execution policy blocks local scripts, including the virtual environment's activation script.

**Verification:** Run `Get-ExecutionPolicy -List`. A policy of `Restricted`, or `Undefined` in every scope on Windows PowerShell 5.1, blocks the script.

**Resolution:** Allow scripts for the current window only with `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, then activate again. The setting ends with the window and changes no machine or user policy.

**References:** [Windows (PowerShell)](installation.md#windows-powershell).

### Windows PowerShell: `curl -X POST ...` fails with "A parameter cannot be found"

**Symptom:** The bash `curl` examples fail in Windows PowerShell with `A parameter cannot be found that matches parameter name 'X'`, or print an unexpected object.

**Cause:** In Windows PowerShell 5.1, `curl` is an alias for `Invoke-WebRequest`, not the curl program, and PowerShell does not use backslash line continuation.

**Verification:** Run `Get-Command curl`. `CommandType` is `Alias` when the alias is in effect.

**Resolution:** Call `curl.exe` explicitly, or use `Invoke-RestMethod` with a `ConvertTo-Json` body as shown in [Windows (PowerShell)](installation.md#windows-powershell). Continue lines with a trailing backtick.

**References:** [Windows (PowerShell)](installation.md#windows-powershell).

### Windows: `make` is not recognized, or `pip install -e ".[dev]"` cannot resolve `sqlite-vec`

**Symptom:** `make` is not recognized, or the development install reports `ResolutionImpossible` with `sqlite-vec` listed as having no matching distribution.

**Cause:** The `Makefile` needs a POSIX shell. Separately, `sqlite-vec`, required through `langgraph-checkpoint-sqlite`, had no Windows ARM64 distribution when this was checked on CPython 3.14.

**Verification:** Run `python -c "import platform; print(platform.machine())"`. `ARM64` means the second cause can apply.

**Resolution:** Use WSL 2 for development, or an x64 Python, as described in [Development Setup, Windows](development.md#windows). Installing the runtime package alone (`pip install azure-functions-langgraph`) does not pull `sqlite-vec` through the development extra.

**References:** [Development Setup, Windows](development.md#windows).

### ImportError: LangGraphApp requires 'azure-functions' and 'langgraph'

**Symptom:** Importing the adapter raises the error in this heading.

**Cause:** `azure-functions` or `langgraph` is missing from the environment used by the host.

**Verification:** Check the active environment against the [installation requirements](installation.md#requirements), then retry the import in that same environment.

**Resolution:** Follow [Installation](installation.md) in the host's environment rather than installing into a different Python environment.

**References:** [Quickstart prerequisites](getting-started.md#prerequisites).

### TypeError: Graph must have an invoke() method

**Symptom:** `register()` rejects the supplied graph object.

**Common causes:**

- Passing an uncompiled `StateGraph` instead of calling `.compile()` first
- Passing a plain function instead of a compiled graph object

**Verification:** Inspect the object passed to `register()`, not just the builder used to create it. It must expose `invoke(input, config)`.

**Resolution:**

```python
# Wrong — passing uncompiled graph
builder = StateGraph(AgentState)
builder.add_node("chat", chat)
app.register(graph=builder, name="agent")  # TypeError!

# Correct — compile first
graph = builder.compile()
app.register(graph=graph, name="agent")
```

**References:** [Graph registration API](api.md#langgraphapp).

### ValueError: Graph 'name' is already registered

**Symptom:** A registration raises the duplicate-name error.

**Cause:** Each graph name must be unique within a `LangGraphApp` instance.

**Verification:** Check earlier `register()` calls on the same app for the name in the error.

**Resolution:** Use distinct names for each graph:

```python
app.register(graph=graph_a, name="agent_a")
app.register(graph=graph_b, name="agent_b")
```

**References:** [Graph registration API](api.md#langgraphapp).

### 501: Graph does not support streaming

**Symptom:** The stream endpoint returns HTTP 501.

**Cause:** The registered graph does not have a `stream()` method, as with invoke-only graph implementations.

**Verification:** Inspect the registered object's streaming methods and the selected transport.

**Resolution:** Use the invoke endpoint for an invoke-only graph, or register a graph supporting the requested streaming method.

**References:** [Native HTTP usage](usage.md#endpoints-overview).

### Streaming responses arrive all at once

**Symptom:** SSE chunks arrive together instead of incrementally.

**Cause:** `LangGraphApp` classic routes buffer all chunks before returning one SSE-formatted response.

**Verification:** Check whether the app uses `LangGraphApp` or the separate experimental `StreamingLangGraphApp` transport.

**Resolution:** Keep classic routes when buffering is acceptable. For incremental arrival, follow the separate transport's setup; do not mix it with classic routes in one function app.

**References:** [Streaming behavior](production-guide.md#streaming-behavior).

### 422: Validation error

**Symptom:** The endpoint returns HTTP 422 with validation details.

**Cause:** The request body does not match the expected schema.

**Common causes:**

- Missing `input` field (or an explicit `command` for `/invoke`)
- `input` is not a dictionary
- An `input.messages` entry that LangChain cannot turn into a message (non-string
  content, unknown `role`, missing `role` or `content`); the detail is
  `{"loc": ["body", "input", "messages", <index>], "type": "invalid_message"}` (no index when
  `messages` itself is not a list)
  and never echoes the value; checked only for graphs whose `messages` channel uses
  LangChain's `add_messages` reducer, including `add_messages(format=...)` (for example
  `MessagesState`)
- `stream_mode` is neither a string nor a nonempty list of installed LangGraph
  modes, or the selected graph method does not support the requested modes
- `subgraphs` is not a boolean/null, or the selected method does not explicitly
  accept that keyword
- Both `input` and `command`, malformed/null commands, missing/null `resume`,
  extra command keys, or a command without a checkpointer/thread ID

For `interrupt()` answers, use the [explicit resume command](usage.md#resuming-interrupts),
not an `input` dictionary containing a key named `resume`.

**Verification:** Read the response's validation details to identify the rejected field. Compare the selected endpoint and registration with [native JSON inputs and outputs](usage.md#native-json-inputs-and-outputs); non-dictionary input requires its explicit opt-in.

**Resolution:** Ensure your request matches the expected format for that graph:

```json
{
    "input": {"messages": [{"role": "human", "content": "Hello"}]},
    "config": {"configurable": {"thread_id": "abc"}}
}
```

**References:** [Native invocation walkthrough](#no-credentials-native-invocation-troubleshooting).

### 400: Invalid JSON body

**Symptom:** HTTP 400 reports an invalid JSON body.

**Cause:** The request body is not valid JSON.

**Verification:** Check JSON syntax in the body actually sent, including shell quoting; distinguish this error from configuration admission below.

**Resolution:** Send valid JSON with the `Content-Type: application/json` header.

**References:** [Baseline valid invocation](#step-1-baseline-valid-invocation-200-ok).

### 400: Native client configuration is rejected

Since v0.13.0, native invoke and stream routes on both `LangGraphApp` and
`StreamingLangGraphApp` accept only `config.configurable` from clients, with
`thread_id` as the sole default key. Unapproved configurable keys, unknown
configuration fields and client-supplied execution controls such as
`recursion_limit` produce a sanitized HTTP 400 before authorization, locking or
graph execution. This is distinct from malformed JSON or a graph failure.
Platform, Durable and Service Bus transports do not use this admission policy.

**Fix:** Bind trusted execution defaults on the server, and explicitly register
only application fields whose values are safe for clients to choose. For an
existing compiled `graph` and app:

```python
graph = graph.with_config({"recursion_limit": 25})
app.register(graph, "agent", allowed_configurable_keys=frozenset({"locale"}))
```

A client can then send:

```json
{
  "input": {"messages": [{"role": "human", "content": "Hello"}]},
  "config": {"configurable": {"thread_id": "abc", "locale": "en"}}
}
```

Do not work around the rejection by broadly trusting request configuration.
Internal `__*` keys remain forbidden. Allowing `checkpoint_id` or `checkpoint_ns`
grants checkpoint selection and requires corresponding ownership checks in the
transport's authorizer. An allowlist, a thread ID and an Azure Functions key do
not establish per-thread ownership.

See [native configuration admission](configuration.md#native-client-configuration-admission),
[Upgrading](adapter-reference.md#upgrading) and the
[v0.13.0 release notes](https://github.com/yeongseon/azure-functions-langgraph-python/releases/tag/v0.13.0).

### RuntimeError at startup: Platform thread records are process-local

With `platform_compat=True`, accessing `app.function_app` raises `RuntimeError`
if the thread store is still `InMemoryThreadStore` and either
`AZFUNC_LANGGRAPH_THREAD_STORE` has a non-empty value other than `inmemory`, or
`AZFUNC_LANGGRAPH_LOCK_BACKEND` has a non-empty value other than `inprocess`
(for example `distributed`). The lock-backend check was
added in v0.13.0: a distributed lock alone does not share thread records across
workers. This startup failure is separate from a request-time HTTP 400.

**Fix for scale-out:** Configure a shared thread store such as
`AzureTableThreadStore` on `app.thread_store` before accessing
`app.function_app`, together with a suitable distributed thread lock and
checkpoint store. Follow the [persistent storage setup](adapter-reference.md#persistent-storage-v04)
and [production locking guide](production-guide.md#distributed-thread-locking).
Do not disable the guard to hide a multi-instance configuration problem.

**Fix for single-process local development:** Use the local in-process setup
and unset both guard variables. This is a local development path, not a safe
scale-out configuration. Shared stores and locks do not provide exactly-once
execution or replace application authorization and per-thread ownership checks.

See [Upgrading](adapter-reference.md#upgrading) and the
[v0.13.0 release notes](https://github.com/yeongseon/azure-functions-langgraph-python/releases/tag/v0.13.0).

### Graph execution fails with 500

The graph raised an exception during `invoke()` or `stream()`. Check the Azure Functions logs for the full traceback.

**Common causes:**

- LLM API key not configured
- Network connectivity issues
- Invalid graph state

Check logs:

```bash
func start --verbose
```

### Native invoke or stream returns 500 `Thread lock could not be released`

`POST /api/graphs/{name}/invoke` and the buffered `.../stream` return the standard JSON 500
with this detail and an `X-Request-ID` if the graph finished but the thread lock backend
raised while releasing the lock. The result is not returned, and the run is reported to a
`RunObserver` as `started` followed by `failed`. If the graph itself failed as well, its
error response is the one returned and the release failure is only logged. The bundled
`InProcessThreadLock` and `AzureBlobLeaseThreadLock` do not raise from `release`, so this
points at a custom
`ThreadLock` that does.

This response does **not** imply rollback: the graph ran, so its checkpoint and any tool
side effects may already exist. Before retrying, read the thread state and checkpoint
history to reconcile what happened. Do not blindly repeat a non-idempotent run; the adapter
does not promise exactly-once execution. The lock may still be held until the backend lets
it go, so a retry can answer 409 meanwhile. Compare `Thread lock could not be acquired`:
that 500 means the lock backend failed *before* the graph started.

Inspect the server log for `thread lock release failed` and its traceback, which names the
backend error. Fix the backend so that `release` logs and returns, as the `ThreadLock`
contract asks. The Platform routes report their own release failures (see below).

### Platform state update returns 500 during lock release

`POST /threads/{thread_id}/state` returns the sanitized error
`Internal error releasing thread state lock` if the update succeeded but the
store-backed or outer thread lock could not be released. A deleted thread or a
store release that leaves another owner's lock intact also prevents an
unqualified success, and so does a release the store refuses as stale: the
update no longer owned the thread because `reset_stale_locks` reclaimed it
while `update_state` was running, or because another run acquired it (and
possibly finished) in the meantime. The bundled stores report exactly whether
the release was applied, so this holds even when the reclaim left the thread at
the status the update asked for; a custom store that cannot say so is judged by
the returned thread alone (see the adapter reference). If the graph update
itself failed, its original error response is preserved and secondary cleanup
failures are logged. State updates do not emit run-lifecycle observer events.

This response does **not** imply rollback: the checkpoint may already be
committed. Before retrying, read the thread state and checkpoint/history to
reconcile the intended change. Do not blindly repeat a potentially
non-idempotent update; the adapter does not promise exactly-once updates.

Inspect server logs for the failing cleanup boundary. While the store row is
still `busy`, a subsequent update is rejected with 409. Recover ownership only
after confirming the old writer has stopped, using the captured owner token or
the Table store's expired-lock recovery procedure. Never clear a newer owner's
lock to make a retry succeed. Successful cleanup restores the prior terminal
status (`idle`, `interrupted`, or `error`); a failed graph update targets `error`.

### Platform state update returns 409 for a thread that just finished running

`POST /threads/{thread_id}/state` answers 409 `State updates are not supported
while a run is active` when it reads the thread as `busy`, which is what a thread
with an active run gets. The handler reads the thread before it takes any lock
and goes back to the status it read, and a store refuses to release to `busy`. If
the run finished between that read and the moment the update would take the store
lock, the terminal status that run left cannot be recovered (taking the lock
overwrites it), so the update is refused before it takes a lock or runs
`update_state`. This request changes nothing and creates no lock token; unless
another writer changes the thread, it keeps the terminal status and the cleared
token that the finished run left. Retry the request once the thread is available.
A thread that is still busy gets the same 409.

### A second Durable run on the same thread skips the graph

Symptom: two runs on one `thread_id` where the second run returns the first run's
state and its nodes never execute (no tool call, no new checkpoint). Cause: the
create-run body's `config.configurable` carries a `run_id` key (for example
`{"configurable": {"run_id": "job-1"}}`) and both runs send the same value.

This is LangGraph's own reserved-key behaviour, not something this adapter does.
The adapter never writes `run_id` into `config`; it only adds `thread_id`. In
LangGraph, `run_id` (with `thread_id`, `checkpoint_id`, `checkpoint_ns`, `task_id`,
`assistant_id` and `graph_id`) is copied from `configurable` into the run
`metadata`, the checkpointer stores that metadata, and on the next invoke on the
thread LangGraph treats a run whose `metadata.run_id` equals the stored one as a
**re-entry into an ongoing run** (a resume) rather than a fresh run, so the new
input is not applied and the completed checkpoint is returned. Verified against
`langgraph` 1.2.11 (`langgraph/_internal/_config.py` `_PROPAGATE_TO_METADATA`;
`langgraph/pregel/_loop.py` `_first`); `tests/test_durable_replay_idempotency.py`
uses the key `app_run_id` for this reason.

Fix: do not put `run_id` in `config.configurable`. The Durable `run_id` is the
top-level create-run body field (and the Durable instance id), not a
`configurable` entry. For an application-level idempotency key use a name that
LangGraph does not reserve, such as `app_run_id` or `idempotency_key`.

## No-credentials native invocation troubleshooting

Newcomers starting with credential-free examples (such as `examples/simple_agent`) often encounter errors on their first HTTP invocation. Because the Azure Functions runtime abstracts request handling, it can be hard to tell whether an error comes from the HTTP transport envelope, native configuration admission, or the inner LangGraph graph itself.

This walkthrough uses the shipped [`examples/simple_agent`](../examples/simple_agent/) app—a deterministic two-node graph (`greet` → `farewell`) requiring **no Azure subscription, no storage emulator, and no model API keys**.

Platform (`/threads`, `/runs`, `/assistants`) and Durable (`async_runs="durable"`) endpoints use separate state stores, locking protocols, and admission rules and are intentionally out of scope here.

### Setup

Before starting the host, ensure dependencies are installed (see the
[`simple_agent` Run locally section](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/simple_agent/README.md#run-locally)):

```bash
cd examples/simple_agent
pip install -r requirements.txt
func start
```

### Step 1: Baseline valid invocation (200 OK)

In a second terminal, send a valid invocation request:

```bash
curl -X POST http://localhost:7071/api/graphs/simple_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'
```

**Observed Response (`200 OK`):**

```json
{
  "output": {
    "messages": [
      {"role": "human", "content": "World"},
      {"role": "assistant", "content": "Hello, World! Goodbye!"}
    ],
    "greeting": "Hello, World!"
  }
}
```

The response includes the header `X-Request-ID: <request-id>` (a 32-character hex string)
matching the internal run ID.

### Step 2: Request schema error — missing input envelope (422 Unprocessable Entity)

A common mistake when transitioning from standalone Python `graph.invoke({...})` is sending
the bare state payload without the transport envelope:

```bash
curl -X POST http://localhost:7071/api/graphs/simple_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "human", "content": "World"}], "greeting": ""}'
```

**Observed Response (`422 Unprocessable Entity`):**

```json
{
  "error": "error",
  "detail": [
    {
      "loc": ["input"],
      "type": "missing"
    }
  ],
  "request_id": "<request-id>"
}
```

**Root cause & Fix:** The native adapter expects an `InvokeRequest` envelope:
`{"input": {...}, "config": {...}}`. Wrap your state dict inside `"input"`.

### Step 3: Configuration admission error — unapproved controls (400 Bad Request)

Native invoke and stream routes enforce an admission policy before execution, locking, or
authorization. Passing execution controls like `recursion_limit` or unapproved configurable
keys results in immediate rejection:

```bash
curl -X POST http://localhost:7071/api/graphs/simple_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{
    "input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""},
    "config": {"recursion_limit": 25}
  }'
```

**Observed Response (`400 Bad Request`):**

```json
{
  "error": "error",
  "detail": "Only config.configurable is client configurable",
  "request_id": "<request-id>"
}
```

Similarly, sending an unapproved key inside `config.configurable` returns:

```json
{
  "error": "error",
  "detail": "Unapproved config.configurable field",
  "request_id": "<request-id>"
}
```

**Root cause & Fix:** Client requests cannot override server execution limits. Bind defaults
on the server using `graph = graph.with_config({"recursion_limit": 25})`, or register
allowed keys via `app.register(graph, "agent", allowed_configurable_keys=frozenset({"locale"}))`.

### Step 4: Distinguishing adapter rejections from graph failures

| Status | Where failure occurs | Error shape in HTTP response | Where to look |
| --- | --- | --- | --- |
| **`400`** | Admission policy | `{"error": "error", "detail": "Only config.configurable is client configurable", "request_id": "..."}` | HTTP response body. Fix client payload or bind config on server. |
| **`422`** | Pydantic envelope validation | `{"error": "error", "detail": [{"loc": ["input"], "type": "missing"}], "request_id": "..."}` | HTTP response body. Ensure payload is wrapped in `{"input": {...}}`. |
| **`500`** | Graph execution inside a node | `{"error": "error", "detail": "Graph execution failed", "request_id": "..."}` | **Functions host console log**. Internal stack traces are intentionally redacted from the HTTP body to prevent data leaks. |

Graph exception text and tracebacks are written to server logs, so graph code must not put secrets into exception messages.

### Focused validation & Out-of-scope checks

- **Reproduced locally with:** Azure Functions Core Tools 4.8.0, Python 3.11/3.14, `azure-functions-langgraph` 0.13.0, and `examples/simple_agent`.
- **Intentionally not run:** Live Azure cloud deployments, Azurite storage emulator tests, Durable run orchestrations (`async_runs="durable"`), and Platform SDK routes (`/threads`, `/runs`), which are outside the native invocation scope.

## Storage and persistence settings

The Functions host has its own storage (`AzureWebJobsStorage`), which is separate from graph persistence (the checkpointer, the thread lock and the thread store). A failure at import or indexing time stops the host from registering routes: the host logs `Worker failed to index functions` and every route answers 404. A failure at the first request is different: `/api/health` answers 200 and only the first request that touches persistence fails. `/api/health` is a liveness check; it proves neither that storage nor the lock is usable.

### What you will see and what to do

These sanitized first-run observations were reproduced locally on 2026-11-29
with Core Tools 4.8.0, Python 3.11 and Azurite, not against Azure. Startup failures
in that audit refused connections rather than producing an adapter HTTP body.

| Failure | What you will see | What to do |
| --- | --- | --- |
| Missing required setting | Before the example guard: `KeyError: 'AZURE_STORAGE_CONNECTION_STRING'`. Updated examples name the missing/empty setting and configuration location. | Put the named setting in `Values` in `local.settings.json` locally, or Function App settings in Azure. Do not print its value when diagnosing. |
| Wrong storage key | `HttpResponseError: Server failed to authenticate the request. Make sure the value of the Authorization header is formed correctly including the signature.` (`ErrorCode:AuthorizationFailure`); indexing fails. | Check the account/key pairing and whether the key was rotated; verify the correct endpoint and permissions. Never paste keys into logs or an issue. |
| Storage unreachable | Previously, the Blob + Table example (now a `production_persistent_agent` variant) stalled about 64 seconds, then `Requesting metadata from worker failed.` with `Microsoft.Azure.WebJobs.Script.Grpc: The operation has timed out.`; no HTTP response. | Check emulator/service availability, DNS, endpoint, firewall and private-network access. Only existing one-time startup probes in the user-facing Blob/Table examples use 3-second connection/read timeouts and `retry_total=0`; long-lived clients retain SDK defaults for later checkpoint, lease and thread operations. These are per-request budgets, not a hard total bound on DNS, identity acquisition or a multi-request operation. Cosmos upstream has no timeout injection seam and retains its defaults. |
| Missing or wrong function key | `401` with an empty body, for both missing and non-empty wrong keys. The Functions host answers before the adapter; no adapter request ID is expected. | Supply the correct key in `x-functions-key` (preferred) or `?code=<function-key>`; never put real keys in shared URLs. Core Tools normally disables key enforcement unless started with `--enableAuth`. |
| Distributed declaration with in-process defaults | `AZFUNC_LANGGRAPH_LOCK_BACKEND='distributed' requires a distributed thread_lock backend` and says the app still uses `InProcessThreadLock`; indexing fails. | Wire shared storage and a distributed lock explicitly; see [hosting topology configuration](configuration.md#topology-validation). Unset declarations only for intentional single-process local development, not to bypass production safety. |
| Graph exception | HTTP `500`, `detail: "Graph execution failed"`, `request_id` and `X-Request-ID`; exception details appear only in server logs. | Correlate the request ID with host logs and repair the graph/dependency. See [native error distinctions](#step-4-distinguishing-adapter-rejections-from-graph-failures). |
| Tutorial's empty host storage | `Process reporting unhealthy: Unhealthy` and `Unable to create client for AzureWebJobsStorage`, while web/script host lifecycle entries remain Healthy and HTTP calls succeed. | Expected on the tutorial's local HTTP-only, no-emulator path: host storage is intentionally empty. This does not validate persistence or justify empty storage in Azure; the tutorial deploy step creates host storage. |

| What you see | When it appears | What the host or Python shows (observed) | What to check |
| --- | --- | --- | --- |
| Postgres setting missing | Import, host indexing fails | Before the guard in the Postgres example (now the `postgres` variant of `production_persistent_agent`): `KeyError: 'LANGGRAPH_POSTGRES_CONNECTION_STRING'`. With the guard: `RuntimeError` saying `LANGGRAPH_POSTGRES_CONNECTION_STRING is not set or is empty.` | Set `LANGGRAPH_POSTGRES_CONNECTION_STRING` in `local.settings.json` or the Function App settings. |
| Postgres setting empty | Import, host indexing fails | Before the guard, the empty string reached libpq defaults and a local socket attempt: `connection failed: connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: FATAL:  role "<your OS user name>" does not exist` (the role is the operating-system user name of the machine that runs the host). With the guard in this example, missing and empty now give the same message. | Same as above. |
| Postgres unreachable | Import, host indexing fails | `connection failed: connection to server at "127.0.0.1", port 1 failed: Connection refused`; the password does not appear. Setting `LANGGRAPH_POSTGRES_SETUP=true` failed at the connection, before any setup. | Host, port, firewall and `connect_timeout` in the connection string. |
| Neither blob URL nor connection string (`production_persistent_agent`) | Import, host indexing fails | `Set AZURE_STORAGE_BLOB_ACCOUNT_URL for Managed Identity, or AZURE_STORAGE_CONNECTION_STRING for Azurite/local dev.` | Set one of the two settings. |
| Malformed storage connection string | Client construction | `Connection string is either blank or malformed.` for both the Blob and Table SDK clients. Constructors also accepted trailing semicolons and an endpoint-only Blob string (an anonymous client); the Table client rejected a Blob-only string with `Connection string missing required connection details.` Accepting a string at construction does not prove it can authenticate. | Check the string format and that it carries the details for the service in use. |
| Unreachable Blob endpoint with `LANGGRAPH_AUTO_CREATE_STORAGE=true` | Import | Historical observation: 79 to 84 s at import with default SDK retries, then worker metadata timed out at about 60 s (`Requesting metadata from worker failed.`). Only the user-facing example's one-time startup probes now use 3-second connection/read timeouts and no SDK retries; later calls retain SDK defaults. | Pre-create the container and leave `LANGGRAPH_AUTO_CREATE_STORAGE` unset in production, as the example README says; check endpoint/network access. |
| Missing container | First request | Health 200; the first native invoke returned 500 with the standard JSON error body: `detail` was `Thread lock could not be acquired` (the example turns the distributed lock on by default and it fails first), with a `request_id` and an `X-Request-ID` header. With `LANGGRAPH_ENABLE_DISTRIBUTED_LOCK=false` the checkpointer failed inside the run and `detail` was `Graph execution failed`. Before #932 the lock failure escaped the handler and the host answered 500 with an empty body (0.13.0). Host log: `ResourceNotFoundError: The specified container does not exist.` with `ErrorCode:ContainerNotFound`. | Create the checkpoint container, or enable auto-create in development. |
| Missing table | First request | Health 200; the first `POST /api/threads` returned 500 with an empty body. Host log: `ResourceNotFoundError` with `"code":"TableNotFound"`. | Create the thread table, or enable auto-create in development. |
| Table bootstrap warning | Import, first request may fail later | `Table create skipped at cold start (table=langgraphthreads): ... First real operation may fail if the table is missing.` It is emitted through Python logging and, in the observed run, was not present in the default host log. | Check that the Table endpoint is reachable and the table exists. |

### Where to look

The host log is the only place that names the cause of a first-request storage failure. A native route answers with the standard JSON error body, which carries a `request_id` and a generic `detail` but not the cause; a Platform route whose thread store fails still answers with an empty body. Under the example's static startup error, the chained exception holds the SDK's own message and is the only place that names the cause of the startup failure; for an unreachable Blob endpoint it was observed in Python as `ServiceRequestError` with `Failed to establish a new connection: [Errno 111] Connection refused`. In the experiment, the synthetic credentials placed in the settings did not appear in the captured exception text, the logging output or the host log, for these versions and configurations; this is not a guarantee.

### Not reproduced

These could cause failures but were not observed, so they are possible causes, not observed symptoms:

- A missing managed-identity data role. A `403` alone does not prove a missing role: identity selection, role scope, propagation delay and network rules all produce one.
- A deployed app with an empty `AzureWebJobsStorage`.
- SAS-authenticated recovery.
- Storage URL userinfo variants.

These are local observations, not Azure certification: Core Tools 4.8.0, `azure-functions-langgraph` 0.13.0 (the missing container and missing table rows were observed again on `main` after #932), `azure-storage-blob` 12.31.1, `azure-data-tables` 12.7.0, `azure-core` 1.41.0, `psycopg` 3.3.9 and Azurite 3.35.0, with local HTTP-only host runs.

## Getting help

- [GitHub Issues](https://github.com/yeongseon/azure-functions-langgraph-python/issues) — questions, bug reports, and feature requests
