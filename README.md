# Azure Functions LangGraph

Run your existing [LangGraph](https://github.com/langchain-ai/langgraph) graph as Azure Functions
HTTP endpoints without writing request wrappers. This is a deployment adapter, not an agent
builder and not a replacement for the LangGraph Platform.

[![PyPI](https://img.shields.io/pypi/v/azure-functions-langgraph.svg)](https://pypi.org/project/azure-functions-langgraph/)
[![CI](https://github.com/yeongseon/azure-functions-langgraph-python/actions/workflows/ci-test.yml/badge.svg)](https://github.com/yeongseon/azure-functions-langgraph-python/actions/workflows/ci-test.yml)
[![Docs](https://img.shields.io/badge/docs-yeongseon.dev-blue)](https://yeongseon.dev/azure-functions-python/langgraph/)

[한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md)

## Why use it

- **Your graph stays unchanged.** Register a compiled graph (`StateGraph`, a Functional API
  entrypoint, LangChain `create_agent`, Deep Agents) with `LangGraphApp` and get invoke, stream
  and state routes on the Azure Functions Python v2 model.
- **Hosted results follow direct LangGraph calls.** Selected official scenarios are compared
  against direct execution; see the [upstream compatibility matrix](docs/upstream-compatibility.md).
  Not every upstream API is exposed over HTTP.
- **Opt in to what you need later:** checkpoint backends, thread locks, interrupt/resume over
  HTTP, server-owned runtime context, run observers.

## When not to use it

- You need the full LangGraph Platform or Agent Server API. The optional Platform surface is
  [partial and experimental](COMPATIBILITY.md).
- You expect per-user authorization out of the box. Function keys are app-level access, not user
  or thread ownership; your application must authorize (see [security](docs/security.md)).
- You need token-by-token streaming by default. Classic stream routes return **buffered SSE**;
  `StreamingLangGraphApp` is a separate, experimental transport.
- You run several writers without shared lock and storage. Defaults are process-local.

## Installation

Python 3.11–3.14 (3.15 is outside the declared range; see the
[installation probe evidence](docs/python-315-probe.md)). Hosting support depends on the chosen
plan and runtime; see [deployment](docs/deployment.md).

```bash
pip install azure-functions-langgraph
```

A git tag or GitHub Release alone does not mean a version is on PyPI; the tagged versions without
files there are listed in [release status](docs/release-status.md).

## Quick Start

Save as `function_app.py` in a Functions app with `host.json`:

```python
from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from azure_functions_langgraph import LangGraphApp


class State(TypedDict):
    message: str


builder = StateGraph(State)
builder.add_node("echo", lambda state: {"message": state["message"]})
builder.add_edge(START, "echo")
builder.add_edge("echo", END)
app = LangGraphApp()
app.register(builder.compile(), "echo")
func_app = app.function_app
```

Run `func start`, then POST `{"input":{"message":"hello"}}` to
`http://localhost:7071/api/graphs/echo/invoke`; the result is
`{"output":{"message":"hello"}}`. Deployed routes require a function key by
default (see [native endpoint auth levels](docs/configuration.md#native-endpoint-auth-levels)).
Follow the [5-minute tutorial](docs/tutorial-5-min.md) for complete
project files, local setup and deployment. To start from a new Functions project
of your own, the Quickstart's section
[Start from a new Functions project](docs/getting-started.md#start-from-a-new-functions-project)
shows the scaffolding.

## Next: pick the feature you need

| I want to... | Read |
| --- | --- |
| Pause and resume a graph over HTTP (`command.resume`) | [resuming interrupts](docs/usage.md#resuming-interrupts) |
| Host a Functional API entrypoint or non-dictionary state | [native JSON inputs and outputs](docs/usage.md#native-json-inputs-and-outputs) |
| Give nodes a server-owned `context` | [runtime context](docs/usage.md#server-owned-runtime-context) |
| Host LangChain `create_agent` or Deep Agents | same registration; [adoption matrix](docs/upstream-compatibility.md#adoption-scenario-matrix) for what is verified |
| Add routes to an existing Functions app (Experimental) | [existing-app composition](docs/usage.md#existing-app-composition-experimental) |
| Check an official LangGraph scenario | [scenario matrix](docs/upstream-compatibility.md#representative-scenario-matrix) and the [official basic example](examples/official_langgraph_basic/) |

Check your installed adapter version: evidence recorded for a candidate build does not
automatically apply to a published wheel.

## Deploy to Azure (default path)

One path, start to finish: the [**5-minute tutorial**](docs/tutorial-5-min.md):
local invoke, minimal Azure resources, publish, authenticated cloud invoke, cleanup.
Stateless graphs need only the Storage Account Azure Functions itself requires.
Premium, Blob/Table persistence, Platform compatibility, Managed Identity and
distributed locks are **optional** next steps in the
[advanced deployment guide](docs/deployment.md). Cloud steps are not claimed
as certified beyond the stability table below.

## Stability — rolling 0.x, per surface

The package classifier is **Beta**; not every surface is production-ready. Changes follow
[CONTRIBUTING.md](CONTRIBUTING.md#breaking-change-classification) on the rolling 0.x line.

| Surface | Tier | Contract |
| --- | --- | --- |
| `LangGraphApp` construction, native invoke/stream/state HTTP endpoints, auth levels | Stable | Preserve supported calls; incompatible changes require explicit classification and migration |
| Checkpoint backends, thread locks, async runtime, `version="v2"`, `RunObserver` | Beta | Shape settled; refinements remain possible across minor releases |
| Platform compatibility, true HTTP streaming, Service Bus and Durable lifecycle, `LangGraphApp.to_blueprint()` | Experimental | Opt-in; may change between minor releases |

Function keys are not user or thread ownership, and default locks and Platform thread records are
process-local; shared writers need explicit distributed storage and locking (see the
[production guide](docs/production-guide.md#distributed-deployment) and
[security boundaries](docs/security.md)). A Blob lease does not fence checkpoint writes once it is
lost; the opt-in `guard_checkpoint_writes` guard only reduces writes after the lock *detects* loss
and is not fencing ([contract and limits](docs/production-guide.md#opt-in-guard-for-blob-checkpoint-writes-790)).
The experimental Platform SDK has its own [adoption checklist](docs/adapter-reference.md#sdk-adoption-checklist).

## Recommended learning path

Optional, after the [default path](docs/tutorial-5-min.md); each app is independent, not a
prerequisite for the next:

1. [Azure OpenAI agent](examples/azure_openai_agent/) (chat, memory and tool-calling graphs)
2. [Persistent production wiring](examples/production_persistent_agent/)
3. [Official LangGraph guide graph with minimal changes](examples/official_langgraph_basic/)

For one observed keyless deployment and its measured limits, see the
[Flex Consumption + Blob production reference](docs/production-reference.md). Examples run with
deterministic fake models and need no cloud credentials.

## Documentation

1. [Installation](docs/installation.md), [Quickstart](docs/getting-started.md), [5-minute tutorial](docs/tutorial-5-min.md)
2. [Deployment](docs/deployment.md), [production guide](docs/production-guide.md), [security](SECURITY.md)
3. Reference: [configuration](docs/configuration.md), [native HTTP usage](docs/usage.md),
   [adapter reference](docs/adapter-reference.md), [architecture](docs/architecture.md),
   [troubleshooting](docs/troubleshooting.md), [examples](examples/README.md)

Maintainers: [Contributing](CONTRIBUTING.md), [product scope](PRD.md), [design](DESIGN.md),
[release process](docs/release_process.md). AI tooling: [llms.txt](llms.txt),
[llms-full.txt](llms-full.txt), [AGENTS.md](AGENTS.md).

## Contributing

See the [Contributing Guide](CONTRIBUTING.md) for setup, checks and the pull request workflow.
Starter work: [good first issue](https://github.com/yeongseon/azure-functions-langgraph-python/labels/good%20first%20issue)
and [help wanted](https://github.com/yeongseon/azure-functions-langgraph-python/labels/help%20wanted)
(either list can be empty). Before starting, read [Issue or direct PR?](CONTRIBUTING.md#issue-or-direct-pr)
and [Contributor-reserved issues](CONTRIBUTING.md#contributor-reserved-issues).

Part of the Azure Functions Python DX Toolkit. Integrated application recipes
live in the [cookbook](https://github.com/yeongseon/azure-functions-cookbook-python);
this package owns serving compiled graphs, not prompts, models or tool frameworks.

Independent community project; not affiliated with Microsoft or LangChain.
Azure, Azure Functions and LangGraph are their owners' trademarks. [MIT](LICENSE).
