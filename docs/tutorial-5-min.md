# Deploy a LangGraph agent to Azure Functions in 5 minutes

This tutorial takes you from a compiled LangGraph graph to a running set of HTTP
endpoints — first **locally**, then **on Azure**. Every command below is
copy-pasteable and the request/response contracts are smoke-tested in CI (see
[How this tutorial stays honest](#how-this-tutorial-stays-honest)).

It uses the shipped [`examples/simple_agent`](https://github.com/yeongseon/azure-functions-langgraph-python/tree/main/examples/simple_agent) app — a
minimal two-node graph (`greet` → `farewell`) — so there is nothing to hand-copy.

> **This is the default path.** It is the one recommended way to take a compiled
> graph to Azure: **local invoke → minimal Azure resources → publish → authenticated
> cloud invoke → cleanup**. Everything in [Deployment](deployment.md) (Premium,
> Blob checkpointer, Table thread store, `platform_compat`, Managed Identity,
> distributed locks) is an **optional next step**; none of it is needed to expose
> a graph over HTTP.
>
> **Beta.** The package is Beta; see the [stability table](https://github.com/yeongseon/azure-functions-langgraph-python#stability--rolling-0x-per-surface).
> This tutorial tracks the current `main`.

## What you'll build

A LangGraph graph exposed as Azure Functions HTTP endpoints:

- `POST /api/graphs/simple_agent/invoke` — run the graph synchronously
- `POST /api/graphs/simple_agent/stream` — buffered SSE response
- `GET  /api/health` — anonymous liveness probe (`{"status": "ok"}`)

## Prerequisites

- **git**, **bash** (commands below use bash syntax), and **curl**. On Windows, use WSL 2 or translate the commands with the [Windows (PowerShell) notes](installation.md#windows-powershell); the deploy steps below were written for bash.
- **Python 3.11+**, available as `python3.11` below (substitute your installed 3.11+ executable)
- **Network access** to GitHub, PyPI, and the Core Tools extension-bundle download
- **[Azure Functions Core Tools](https://learn.microsoft.com/azure/azure-functions/functions-run-local) v4** (`func`)
- For the deploy step only: an **Azure subscription** and the **[Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli)** (`az`)

Pinned for the **demo**: Python 3.11 on Flex Consumption (see
[Step 5](#step-5-deploy-to-azure-2-min)). Prerequisite installation and checks are
outside the timed steps; the step durations are estimates, not a reproducible benchmark.
Verify the tooling is present:

```bash
python3.11 --version   # 3.11 or newer; no pre-venv `python` alias required
func --version     # 4.x
```

## Step 1 — Get the example (30s)

```bash
git clone https://github.com/yeongseon/azure-functions-langgraph-python.git
cd azure-functions-langgraph-python/examples/simple_agent
```

The app has five files, plus `README.md` and publish metadata (`.funcignore`):

- `graph.py` — defines and compiles the `StateGraph` (nodes `greet` → `farewell`)
- `function_app.py` — registers the compiled graph with `LangGraphApp` and exposes `app`
- `requirements.txt` — `azure-functions`, `azure-functions-langgraph`, `langgraph`, `langchain-core`
- `host.json` — Azure Functions host configuration
- `local.settings.json` — local worker and empty host-storage settings

The registration is the entire integration — no per-endpoint wiring:

```python
# function_app.py
from graph import compiled_graph

from azure_functions_langgraph import LangGraphApp

langgraph_app = LangGraphApp()
langgraph_app.register(
    graph=compiled_graph,
    name="simple_agent",
    description="A simple two-node greeting agent",
)

app = langgraph_app.function_app
```

## Step 2 — Install dependencies (1–2 min)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

This installs the **published** `azure-functions-langgraph` from PyPI (pinned in
`requirements.txt`), not your checkout. To test unreleased changes, run `make build`
in the checkout, install the requirements first, then install the candidate wheel
over them (`pip install ../../dist/<the wheel file that make build printed>`, for example `azure_functions_langgraph-<version>-py3-none-any.whl`; keep only one wheel in `dist/`, and confirm with `pip freeze | grep functions-langgraph`)
and treat the result as candidate behavior, not published-package behavior. Installing
the wheel after the requirements avoids a resolver conflict with the requirements
file's version range.

> The example's `local.settings.json` sets `AzureWebJobsStorage` to an empty
> value, which is enough for local HTTP-only runs. No storage emulator is needed
> for this path.

> With Core Tools 4.8.0 and this empty setting, the host log shows
> `Process reporting unhealthy: Unhealthy` with
> `azure.functions.webjobs.storage ... Unable to create client for AzureWebJobsStorage`
> a few seconds after `func start` and again about 30 seconds later, while the
> web host and script host lifecycle entries stay Healthy and the routes keep
> answering. It reflects that no storage account is configured for the host in this
> local HTTP-only run and is expected here; the deploy step below creates one.

## Step 3 — Run locally (30s)

```bash
func start
```

You should see the routes registered, including
`graphs/simple_agent/invoke`, `graphs/simple_agent/stream`, and `health`.

## Step 4 — Call it (30s)

In a second terminal:

```bash
# Liveness probe (anonymous)
curl -s http://localhost:7071/api/health
```

```json
{"status": "ok"}
```

```bash
# Invoke the agent
curl -s -X POST http://localhost:7071/api/graphs/simple_agent/invoke \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'
```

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

> If an invocation fails with a 400, 422, or 500, see [no-credentials native invocation troubleshooting](troubleshooting.md#no-credentials-native-invocation-troubleshooting) to diagnose request envelope and admission errors versus graph exceptions.

> For missing settings, storage timeouts, empty-body 401s and expected local health warnings, see [what you will see and what to do](troubleshooting.md#what-you-will-see-and-what-to-do).

```bash
# Stream the agent (buffered SSE — frames flush after the run completes)
curl -sN -X POST http://localhost:7071/api/graphs/simple_agent/stream \
  -H "Content-Type: application/json" \
  -H "Accept: text/event-stream" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'
```

The stream call prints one `event: data` frame per graph step (the input state,
the state after `greet`, then the final state) followed by `event: end`:

```text
event: data
data: {"messages": [{"role": "human", "content": "World"}], "greeting": ""}

event: data
data: {"messages": [{"role": "human", "content": "World"}], "greeting": "Hello, World!"}

event: data
data: {"messages": [{"role": "human", "content": "World"}, {"role": "assistant", "content": "Hello, World! Goodbye!"}], "greeting": "Hello, World!"}

event: end
data: {}
```

> **Local calls are not authenticated; deployed calls are.** `func start` does not
> enforce function keys (unless started with `--enableAuth`), so no key is needed above,
> while the deployed app requires one (Step 5). The empty `AzureWebJobsStorage` is
> likewise a local HTTP-only convenience, not a deployment setting. Errors the
> adapter produces for a failed graph run carry a `request_id` and a generic `detail`
> (stream errors use an `error` frame instead); graph exception text goes only to the host
> log, so keep secrets out of exception messages. Host-level key denials have their own
> response and are not adapter errors.

> The [`simple_agent` README](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/simple_agent/README.md#against-a-deployed-function-app)
> shows these same calls against a deployed app via `BASE=` and `FUNCTION_KEY=`.

That's the local loop — **compile a graph → expose as HTTP → run → call** — in
under 5 minutes.

## Step 5 — Deploy to Azure (2 min)

Create the minimum Azure Functions resources and publish. Pick globally-unique names.

> **Two different "storage" ideas; keep them apart.**
>
> - The **Storage Account** created below is **required by Azure Functions itself**
>   (`AzureWebJobsStorage`: host state, keys, deployment package). Every Function App
>   has one, even for a stateless graph.
> - **Application checkpoint/thread storage** (Blob checkpointer, Table thread store)
>   is **optional** and is *not* created or needed here. `simple_agent` is stateless.
>   See [optional application storage](deployment.md#optional-application-storage)
>   only if you need persistence.

```bash
# 1. Sign in
az login

# 2. Set names (RESOURCE_GROUP + STORAGE + APP must be unique)
RESOURCE_GROUP="rg-langgraph-demo"
LOCATION="koreacentral"
STORAGE="stlanggraph$RANDOM"
APP="func-langgraph-$RANDOM"

# 3. Create the resource group, storage account, and a Python 3.11 Function App
#    on Flex Consumption (the default plan for this minimal demo).
az group create --name "$RESOURCE_GROUP" --location "$LOCATION"

az storage account create --name "$STORAGE" --resource-group "$RESOURCE_GROUP" \
  --location "$LOCATION" --sku Standard_LRS

az functionapp create --name "$APP" --resource-group "$RESOURCE_GROUP" \
  --storage-account "$STORAGE" --flexconsumption-location "$LOCATION" \
  --runtime python --runtime-version 3.11 --functions-version 4 \
  --disable-app-insights true

# 4. Publish this example (run from examples/simple_agent)
func azure functionapp publish "$APP"
```

When publishing finishes, `func` prints the deployed function URLs.

> **Why `--disable-app-insights true`?** By default, `az functionapp create` enables
> Application Insights and automatically provisions a shared Log Analytics workspace
> (`DefaultWorkspace-<subscription id>-<region code>`) in a separate resource group
> (`DefaultResourceGroup-<region code>`, where `<region code>` is an Azure region code,
> not `$LOCATION`). That external workspace survives after `$RESOURCE_GROUP`
> is deleted and incurs pay-as-you-go costs. Passing `--disable-app-insights true`
> prevents creating external monitoring resources, so deleting `$RESOURCE_GROUP`
> at the end removes every resource created for this tutorial. The trade-off:
> Application Insights logs and metrics are disabled for this quick demo. For production
> telemetry, connect an explicit workspace in your resource group (see [deployment](deployment.md)).
> Maintainer verification on 2026-11-27 confirmed that creating the app with
> `--disable-app-insights true` leaves no Application Insights component and no
> `DefaultResourceGroup-*` behind after deleting the resource group (recorded in
> `examples/existing_function_app/README.md` under Azure evidence; covers one run).

> **Not cloud-certified here.** The real-Azure release certification in this repo
> covers a different lane (see the [stability table](https://github.com/yeongseon/azure-functions-langgraph-python#stability--rolling-0x-per-surface)
> and [COMPATIBILITY.md](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/COMPATIBILITY.md)).
> The Flex Consumption + Python 3.11 commands above are the documented demo
> default; they are not claimed as certified. Region availability and quota vary
> by subscription.

> **Why Flex Consumption?** The classic Linux Consumption plan retires on
> **30 September 2028** and receives no new Python versions (3.12 is the last
> one it supports), so new apps should start on
> [Flex Consumption](https://learn.microsoft.com/azure/azure-functions/flex-consumption-plan).
> See [Choose a plan](choose-a-plan.md) for the full comparison.

### Call the deployed app

`LangGraphApp` defaults to `AuthLevel.FUNCTION`, so the invoke/stream endpoints
require a function key (`?code=<FUNCTION_KEY>` or the `x-functions-key` header).
The liveness probe stays anonymous.

```bash
# Liveness (anonymous)
curl -s "https://$APP.azurewebsites.net/api/health"
```

```json
{"status": "ok"}
```

```bash
# Fetch a function key, then invoke
FUNCTION_KEY=$(az functionapp keys list --name "$APP" \
  --resource-group "$RESOURCE_GROUP" --query "functionKeys.default" --output tsv)

curl -s -X POST \
  "https://$APP.azurewebsites.net/api/graphs/simple_agent/invoke?code=$FUNCTION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"input": {"messages": [{"role": "human", "content": "World"}], "greeting": ""}}'
```

The response is the same JSON as the local one (`output.messages` ends with
`"Hello, World! Goodbye!"` and `greeting` is `"Hello, World!"`). Treat the key as a
secret; never commit it.

### Limits to know (not blockers)

- **Cold starts:** a scale-to-zero plan can add seconds to the first request.
- **HTTP timeout:** HTTP-triggered responses are bounded by the platform's HTTP
  request limit regardless of `functionTimeout`; long LLM runs need a different design.
- **Streaming:** `/stream` is **buffered SSE** (frames flush after the run). True
  streaming is the experimental `StreamingLangGraphApp`; see [Usage](usage.md).

A plan change helps with **cold starts** only (see [when to move to Premium](deployment.md#when-to-move-to-premium)).
It does **not** lift the HTTP response limit or make `LangGraphApp` stream incrementally: for those, see
*Timeouts & Cancellation* in the [Production Guide](production-guide.md) (async patterns) and the
true-streaming option in [Usage](usage.md#stream-endpoint).

### Clean up

```bash
az group delete --name "$RESOURCE_GROUP" --yes --no-wait
```

Because `--disable-app-insights true` was passed during creation, no default Log
Analytics workspace was created outside `$RESOURCE_GROUP`. Deleting `$RESOURCE_GROUP`
removes every resource created for this tutorial.

If you omitted `--disable-app-insights true`, Azure CLI created a shared Log Analytics
workspace in `DefaultResourceGroup-<region code>` (not `$LOCATION`). That external
workspace is not removed by deleting `$RESOURCE_GROUP`. Follow the check-and-delete steps in
[deployment.md](deployment.md#check-for-default-monitoring-resources) to inspect candidate
workspaces, verify that no other service uses them, and delete only the specific workspace.

## How this tutorial stays honest

The invoke request/response contract and the health-probe shape shown above are
asserted against the **real `examples/simple_agent` graph** in CI by
[`tests/test_tutorial_smoke.py`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/tests/test_tutorial_smoke.py), which drives
the documented payload through the same native HTTP handler the deployed app
uses. The CI `host-smoke` job (`make host-smoke`) also boots the example under a
real Functions host with `func start`, using the example's own `host.json` and
`local.settings.json` (an empty `AzureWebJobsStorage` and no storage emulator),
and checks the routes, the health probe, the invoke response and the stream call
shown above. That job runs the current source, not the package version pinned in
`requirements.txt`. If the example or the endpoint contract changes, those checks
fail — so the commands here cannot silently drift out of date.

A maintainer also ran every command of Steps 1 to 4 by hand on 2026-12-05 against the
candidate wheel (see [measured first-run timings](onboarding-baseline.md#maintainer-verification-2026-12-05)):
the outputs above matched. That was a local verification, not a newcomer walkthrough and
not an Azure run; Step 5 was not re-run.

To repeat the host boot by hand against the package version pinned in the
example's `requirements.txt` (Core Tools + curl), run
[`tools/smoke_tutorial.sh`](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/tools/smoke_tutorial.sh).

## Next steps

- [Configuration](configuration.md) — auth levels, per-graph overrides, route prefix; [choose an optional capability](configuration.md#choose-an-optional-capability) for streaming, persistence or Durable
- [Usage Guide](usage.md) — full endpoint reference and request/response formats
- [Start from your own project](getting-started.md#start-from-a-new-functions-project): scaffold with `func init` and add the graph
- **Pick an optional capability only when you need it:** use the
  [decision table](configuration.md#choose-an-optional-capability): checkpointer for
  persistence, `StreamingLangGraphApp` for incremental streaming (multiple modes are covered in
  [Usage](usage.md#multiple-modes-and-subgraphs), server-owned runtime context in
  [Usage](usage.md#server-owned-runtime-context)), `async_runs="durable"`
  for long runs
- **LangChain / Deep Agents graphs:** see the verified rows in the
  [compatibility matrix](upstream-compatibility.md#native-http-api-boundary); no separate tutorial path
- **Optional, only when you need them:**
    - [Deployment (advanced guide)](deployment.md): Premium, Blob/Table storage, `platform_compat`
    - [Production Guide](production-guide.md): persistence, distributed locks, Managed Identity, hardening
