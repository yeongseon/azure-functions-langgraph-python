# First-run baseline

Tracker #913 asks for a measured before/after of the first-run path. This page
records that measurement so a later change can be shown as a delta. **Baseline**
is frozen at commit `164993d` on 2026-11-17. **Current** is recomputed from the
repository by `tests/test_onboarding_baseline.py`, which fails when the column is
stale. The path measured is the [5-minute tutorial](tutorial-5-min.md) and
`examples/simple_agent/`.

## What is measured

| Measure | Baseline | Current | Computed from |
| --- | --- | --- | --- |
| Integration code lines | 9 | 9 | `examples/simple_agent/function_app.py` |
| Integration top-level statements | 5 | 5 | `examples/simple_agent/function_app.py` |
| Constructor arguments passed | 0 | 0 | `LangGraphApp(...)` call in `function_app.py` |
| Minimal app files | 5 | 5 | `examples/simple_agent/` |
| Minimal app requirements | 4 | 4 | `examples/simple_agent/requirements.txt` |
| Command lines to the first local response | 6 | 6 | `docs/tutorial-5-min.md`, Step 1 to the first `curl` |
| Command lines to deploy and verify | 13 | 13 | `docs/tutorial-5-min.md`, Step 5 |
| Shell variable assignments among them | 5 | 5 | `docs/tutorial-5-min.md`, Step 5 |
| Manual configuration choices | not recorded | 4 | Tutorial shell assignments excluding command substitutions |
| Public LangGraphApp parameters (snapshot) | 17 | see [API inventory](api-inventory.md) | `LangGraphApp.__init__` (baseline only) |
| Package exported names (snapshot) | 31 | see [API inventory](api-inventory.md) | `azure_functions_langgraph.__all__` (baseline only) |

The two snapshot rows were measured on `main` at `164993d` on 2026-11-17 by
introspecting the source tree (`PYTHONPATH=src`): the parameters of
`LangGraphApp.__init__` without underscore-prefixed internals (19 in the
signature, minus `_registrations` and `_sb_registrations`; all defaulted), and
`len(azure_functions_langgraph.__all__)`. They are not recomputed here; public
API changes are tracked by the [API inventory](api-inventory.md).

## How the current values are computed

`tests/test_onboarding_baseline.py` reads the files and applies these rules:

- **Integration code lines:** non-blank, non-comment lines of `function_app.py`, module docstring excluded.
- **Top-level statements:** top-level statements of that file (`ast`), module docstring excluded.
- **Constructor arguments passed:** positional plus keyword arguments of the `LangGraphApp(...)` call.
- **Minimal app files:** files directly in `examples/simple_agent/`, excluding `README.md` and dotfiles.
- **Minimal app requirements:** non-blank, non-comment lines of `requirements.txt`.
- **Command lines to the first local response:** logical lines in the `bash` fences from `## Step 1` up to and including the first line starting with `curl`. Lines ending in a backslash are joined; blank and `#` lines are skipped.
- **Command lines to deploy and verify:** the same rule over every `bash` fence from `## Step 5` up to `## How this tutorial stays honest`.
- **Shell variable assignments:** those logical lines matching `^[A-Z_][A-Z0-9_]*=`.
- **Manual configuration choices:** values the reader supplies in tutorial shell assignments, excluding command substitutions (the fetched `FUNCTION_KEY`). Current local steps require zero; deployment supplies `RESOURCE_GROUP`, `LOCATION`, `STORAGE`, and `APP`. Shipped `host.json`, `local.settings.json`, registration arguments and requirements are copied unchanged, not reader choices. This counts explicit inputs, not every implicit platform/default decision; the frozen baseline did not record this metric.

## Friction observed

For [tracker #913](https://github.com/yeongseon/azure-functions-langgraph-python/issues/913)'s deployment-choice evidence, see the
[Functions/Foundry paired measurement](functions-foundry-measurement.md):
handwritten Functions and existing-app adapter calls were measured on the same
upstream conversation and non-messages graphs; Foundry stopped at a captured
agent-read permission denial. This is partial evidence, not a latency ranking or
an upstream-listing approval for #371.

- The tutorial starts with a `git clone` of the whole repository, so the path does not show how to add the package to an existing project. That is a separate part of #913.
- With the tutorial's empty `AzureWebJobsStorage` (Core Tools 4.8.0, no storage emulator) the host logs `Process reporting unhealthy: Unhealthy` with `"azure.functions.webjobs.storage":{"status":"Unhealthy","description":"Unable to create client for AzureWebJobsStorage"}` after start, while the web host and script host lifecycle entries stay Healthy and requests keep being answered. The tutorial notes this in Step 2.
- First-run size: 9 code lines, 5 files, 4 requirements, 6 command lines to the first local response and 13 to deploy and verify (5 of them variable assignments).

## Time to first successful local response

A single set of runs on one machine, not a guarantee. Measured 2026-11-17 following the tutorial's steps in a fresh directory, with the example's own files from a fresh clone.

Timing provenance: the frozen code-count baseline is `164993d`; the runs below
installed published 0.12.2, not that source tree. Host timings end at health 200;
invoke timings are request durations, not elapsed time since host start. The
2026-11-28 audit at `578536f` recorded 25.4 s with a cached candidate wheel and
automation, not a literal newcomer walkthrough. These are unpaired samples,
not comparable before/after numbers. `make host-smoke` now prints tutorial
first-health and first-invoke seconds since host launch (excluding install),
with the existing polling/route-discovery overhead.

### Decided candidate timing protocol

Run `make host-smoke` five times on a warm package cache, each from a clean
Python venv installed with the candidate wheel and its `dev` extra. Report the
median and minimum–maximum range of tutorial **first health** and **first invoke**
seconds since host launch; installation, route polling and machine metadata
must be described separately. This is not a newcomer stopwatch walkthrough and
is not comparable with the frozen historical numbers below or paired before/after
evidence. No Azure deployment is included.

Prerequisites outside the timed window: Python 3.11+, a candidate wheel built
with `make build`, its development dependencies, `make`, Core Tools v4, Azurite,
and network access for dependency/extension-bundle downloads. The tutorial host
uses empty host storage; only the native/streaming smoke hosts use the local emulator.

Measured **2026-11-29 UTC** on a shared Linux x86_64 workstation, six Intel
Core i5-9400F CPUs; Python 3.11.15, pip 24.0, Core Tools 4.8.0, Azurite 3.35.0,
candidate adapter 0.14.2 built from `2ce0cec` (no library changes),
`azure-functions` 1.26.0, `langgraph` 1.2.24, `langchain-core` 1.8.5.
Five separately created venvs installed the same wheel using the populated pip
cache; all five complete smoke runs passed, including three streaming tests each.
An earlier terminal-interrupted attempt is excluded; dependency installation was
not timed, and the fifth environment's interrupted install was resumed before
its host run. Shared-machine load and warm Core Tools caches are not controlled.

| Candidate host timing | Sequential successful runs (seconds) | Median | Range |
| --- | --- | --- | --- |
| First health | 4.694 / 4.687 / 4.711 / 5.353 / 4.689 | 4.694 s | 4.687–5.353 s |
| First invoke | 4.731 / 4.723 / 4.746 / 5.394 / 4.724 | 4.731 s | 4.723–5.394 s |

The measured command was `PATH=<clean-venv>/bin:$PATH make host-smoke
HOST_PYTHON=<clean-venv>/bin/python`; the runner imports the installed wheel,
not an editable package. It retains existing polling, assertions and cleanup.

### Maintainer verification 2026-12-05

A hand-run of the tutorial's local Steps 1 to 4 against the **candidate** wheel,
to check the existing first-run path for stale commands. It is a maintainer
verification, not a newcomer stopwatch walkthrough, and not an Azure run.

Provenance: Linux x86_64 shared workstation, six Intel Core i5-9400F CPUs, 1-minute
load average about 15 throughout (heavily loaded, so numbers are noisy); Python 3.11.15,
pip 24.0, Core Tools 4.8.0, Azurite 3.35.0; candidate `azure-functions-langgraph`
0.16.0 built by `make build` from `d0a9aea` (wheel SHA-256
`b91d8d2f57ae6ea897215b7b4fc8c19993b7ff26f8887ba28d2a4710842073b8`), `azure-functions`
1.26.0, `langgraph` 1.2.25, `langchain-core` 1.9.1. `func start --port 7072` ran in
`examples/simple_agent` with its own `host.json` and empty `AzureWebJobsStorage`.

- **Install** (fresh venv, candidate wheel plus the example's requirements, venv creation included): 11.7 s with `pip --no-cache-dir`; 31.6 s with the populated pip cache. The cached run was slower, but the cause was not isolated (machine load and run order were not controlled); the two runs are not comparable.
- **First health / first invoke** (one hand-run, polling every 0.25 s): health 200 after 4.88 s, first invoke response complete at 4.92 s since launch (the invoke request itself took 0.030 s).
- **`make host-smoke`** with a venv from `pip install "<wheel>[dev]"`, five sequential passes (three tests each, all passed). Tutorial first health 5.193 / 4.695 / 4.686 / 5.192 / 5.193 s (median 5.192 s, range 4.686–5.193 s); first invoke 5.234 / 4.730 / 4.721 / 5.231 / 5.233 s (median 5.231 s, range 4.721–5.234 s).
- **Commands checked**: README Quick Start app (invoke `200` with `{"output": {"message": "hello"}}`), tutorial health, invoke and stream, the example README's local and `BASE`/`CODE` calls, and the error cases (invalid JSON `400`, missing `input` `422`, unapproved config `400`, graph exception `500` with only `Graph execution failed` and a `request_id`). Outputs matched the documented samples. A canary string placed in a graph exception message and in an environment variable did not appear in the HTTP body; the exception text appears in the host log, as the troubleshooting page says.
- **Prerequisites actually needed**: `python3.11`, `func` v4, `curl`, network for PyPI and the extension bundle; `git` and `bash` only for the clone and the shell syntax. `make host-smoke` additionally needs Azurite and a venv with the `dev` extra (it includes `requests`).
- **Not run**: Azure deployment (Step 5), a cold Core Tools extension-bundle cache, a literal newcomer walkthrough.

The tutorial installs the **published** line from `requirements.txt`
(`>=0.14.2,<0.15`, which resolves to 0.14.2); these measurements used the candidate
0.16.0 wheel installed over it, so they describe candidate behavior.
Historical built-wheel Azure results (for example 0.14.2 on Flex Consumption in
[upstream compatibility](upstream-compatibility.md)) are historical and are not
certification of this commit.

### Frozen historical timings

| Step | Cold package cache | Warm package cache |
| --- | --- | --- |
| `git clone` | 1.28 s | 1.15 s |
| `python3.11 -m venv .venv` | 3.46 s | 3.51 s |
| `pip install -r requirements.txt` | 10.32 s | 67.47 s |
| `func start` until `/api/health` returns 200, run 1 / 2 / 3 | 4.75 / 5.26 / 5.09 s | 2.81 / 10.05 / 14.52 s |
| Median `func start` to health 200 | 5.09 s | 10.05 s |
| First documented invoke request, run 1 / 2 / 3 | 0.037 / 0.038 / 0.007 s | 0.032 / 0.067 / 0.077 s |

Environment: Ubuntu 22.04.5, Linux 5.15.0-203-generic, 6 CPUs (Intel Core i5-9400F),
Python 3.11.15, pip 24.0, Azure Functions Core Tools 4.8.0,
`azure-functions-langgraph` 0.12.2 from PyPI. "Cold" used `pip install --no-cache-dir`;
"warm" used the default pip cache, whose prior contents were not controlled.
The 1-minute load average was about 20 at the start of both sets (it did not drop
below 3.0 within the polling window) and 25 before the warm host runs, so these
numbers are inflated and noisy. The warm install being slower than the cold one
shows how much the load distorts them; its cause was not investigated, so do not
compare the cold and warm columns.

Prerequisites (not measured and not included above): git, bash, Python 3.11+,
Azure Functions Core Tools v4, curl, and network access (see the tutorial).

## Updating this page

When the example, the tutorial or the constructor changes on purpose, update the
**Current** column in the same pull request; the test fails otherwise. Never edit
the **Baseline** column: the test pins it.
