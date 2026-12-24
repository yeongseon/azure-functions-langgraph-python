---
description: Install azure-functions-langgraph, check Python and Azure Functions prerequisites, and choose optional dependency extras for your existing graph.
---

# Installation

## Requirements

- Python 3.11–3.14 (`>=3.11,<3.15`). Azure Functions has GA support for Python
  3.11, 3.12, 3.13, and 3.14; see
  [Azure Functions supported languages](https://learn.microsoft.com/en-us/azure/azure-functions/supported-languages)
  for the current support window.
- Azure Functions Core Tools (for local development)
- An Azure Functions project using the [Python v2 programming model](https://learn.microsoft.com/en-us/azure/azure-functions/functions-reference-python)

Python 3.15 is not supported. The [isolated 3.15 probes](python-315-probe.md)
record the November 28 pre-release, December 3 final-interpreter and
December 21 CPython 3.15.3 qualification results: the base package and every
extra except `openapi` now install and pass representative contracts on
3.15.3, but the OpenAPI companion still declares `<3.15` and the declared
Pydantic floor has no installable 3.15 wheel, so package metadata and Azure
hosting claims are unchanged.
The declared package range and classifiers cover 3.11–3.14; the configured unit
suite matrix covers those same minors, with the 95% coverage gate and exact
dependency-floor lane on 3.11. This is not a claim that every optional dependency
floor was tested on every interpreter. Local Functions host smoke jobs cover
3.11/3.12, and the separate local host-lanes workflow uses 3.11. Neither local
tests nor successful installation establish Azure plan/runtime support; deployment
evidence remains separately scoped in the
[compatibility policy](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/COMPATIBILITY.md).

## Install from PyPI

```bash
pip install azure-functions-langgraph
```

This installs the package along with its dependencies:

- `azure-functions` — Azure Functions Python SDK
- `langgraph` (>= 1.0, < 2.0) — LangGraph graph runtime
- `pydantic` (>= 2.7.4, < 3.0) — request/response validation

The authoritative constraints live in the package metadata (`pyproject.toml` /
`pip show azure-functions-langgraph`); the list above is a summary.

## Windows (PowerShell)

The tutorials use bash syntax. In Windows PowerShell 5.1 or PowerShell 7 the same
steps look like this.

Create and activate a virtual environment, then install the package:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install azure-functions-langgraph
```

Use any installed Python from 3.11 to 3.14 in place of `-3.11`; `py -0` lists the
interpreters on your machine.

If activation fails with `running scripts is disabled on this system`, the default
execution policy blocks `Activate.ps1`. Allow scripts for the current PowerShell
window only, then activate again. This does not change the machine or user policy:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\Activate.ps1
```

Install Azure Functions Core Tools with `winget`, then open a new terminal so
`func` is on the `PATH`:

```powershell
winget install --id Microsoft.Azure.FunctionsCoreTools -e
func --version
```

Differences from the bash examples:

- **Environment variables.** Use `$env:NAME = "value"` instead of `export NAME=value`.
  It applies only to the current PowerShell session. Put persistent local settings
  in `local.settings.json` (`Values`) instead.
- **`curl`.** In Windows PowerShell 5.1, `curl` is an alias for `Invoke-WebRequest`
  and does not accept `-X`, `-H` or `-d`. Call `curl.exe` explicitly, or use
  `Invoke-RestMethod`, which builds the JSON body for you:

```powershell
# Liveness probe
Invoke-RestMethod http://localhost:7071/api/health

# Invoke a graph (same request as the bash curl example)
$body = @{ input = @{ messages = @(@{ role = "human"; content = "World" }); greeting = "" } } |
    ConvertTo-Json -Depth 5 -Compress
Invoke-RestMethod -Method Post -Uri http://localhost:7071/api/graphs/simple_agent/invoke `
    -ContentType "application/json" -Body $body
```

- **Line continuation.** PowerShell uses a trailing backtick (`` ` ``), not a
  trailing backslash.
- **Streaming.** Use `curl.exe -sN ...` for the buffered or true stream endpoints;
  `Invoke-RestMethod` waits for the whole response before returning.

Checked on Windows 11 ARM64 with Windows PowerShell 5.1 and CPython 3.14: virtual
environment creation, activation after the process-scope policy change, an editable
install from the repository, importing `LangGraphApp`, the `curl` alias, and the
JSON body above. The local `func start` calls were not run on Windows in that
check.

## Add to your requirements

In your Azure Functions project, choose an adapter release range verified for
your application. The following is the intentionally retained published-onboarding
baseline, not a recommendation to use an older release for new projects.
For the latest available release, check [PyPI](https://pypi.org/project/azure-functions-langgraph/)
and verify the graph contracts you need against that installed artifact.

Add the chosen range to `requirements.txt`, for example:

```text
azure-functions
langgraph>=1.0,<2.0
azure-functions-langgraph>=0.17.0,<0.19
```

Pin to the minor range you tested against. A few tagged versions have no files on PyPI (see
[Release status](release-status.md)), so an exact `==` pin to one of them cannot be resolved from PyPI,
while the range above includes published candidates and is not blocked by those missing versions. The default-path example
(`examples/simple_agent`, used by the [5-minute tutorial](tutorial-5-min.md)) and the four
primary learning-path examples use the same `>=0.17.0,<0.19` form. CI certifies only the
primary examples against the published release (see
[Dependency target and clean-install certification](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/examples/README.md#dependency-target-and-clean-install-certification));
other examples may still target an older minor line.

Or if using `pyproject.toml`:

```toml
dependencies = [
    "azure-functions",
    "langgraph>=1.0,<2.0",
    "azure-functions-langgraph>=0.17.0,<0.19",
]
```

## Development installation

To work on the library locally, follow [Development Setup](development.md#setup) for the step-by-step repository setup with Hatch or the local `.venv` bootstrap.

## Verify installation

```python
import azure_functions_langgraph

print(azure_functions_langgraph.__version__)
# X.Y.Z — e.g. 0.10.0
```

```python
from azure_functions_langgraph import LangGraphApp

app = LangGraphApp()
print(app)
# LangGraphApp(auth_level=<AuthLevel.FUNCTION: 'function'>, health_auth_level=<AuthLevel.ANONYMOUS: 'anonymous'>, ...)
```

Deployed graph routes require an Azure Functions key by default (`FUNCTION`); `/api/health` is
`ANONYMOUS` unless `health_auth_level` is set. For local development
behavior, understanding host-level enforcement without cloud keys, and per-graph overrides, see
[native endpoint auth levels](configuration.md#native-endpoint-auth-levels).
