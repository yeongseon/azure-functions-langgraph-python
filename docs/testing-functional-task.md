# Functional API task parity: opt-in native JSON

This is the manifest's `functional-task` case for [the Functional API issue](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1115),
not a new public API or a StateGraph adaptation. Azure is **not covered: no authorization**.
No provider, credentials or paid service is involved; the original computation is deterministic.

## Source and assembly

The original manifest's `langgraph-functional-api-overview-task-py.mdx` contains
only `slow_computation`. Its adjacent
[`task-exec` snippet at the same pinned revision](https://github.com/langchain-ai/docs/blob/e54c90a1e8f39064161d9ccffe17eda0e5585d40/src/snippets/code-samples/langgraph-functional-api-overview-task-exec-py.mdx)
contains the complete runnable workflow. Both snippets and the MIT license were
fetched and checked. `scripts/upstream_baselines/functional_task.py` retains the
complete execution fence, with only a source/copyright header. The task,
entrypoint, `.result()` call and `InMemorySaver` construction are unchanged.
The whole retained fixture SHA-256 is
`ce4b2da999afa337199dbea0afff2e9400c21caa3f1412a43542c76f8074580b`;
the probe refuses a changed fixture until provenance is reverified.

## Current registered-handler contract

The source implementation for [native JSON support](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1132)
registers the unchanged workflow with `native_json=True`. Its handler tests
verify input `3` produces output `6`, GET state returns scalar values `6`, and
explicit null on the same thread returns the completed result `6`. No native
preseed is used. Missing input and both envelope keys must return 422; missing,
malformed, mismatched and unexpectedly permissive transports cannot pass.

The hosted comparison does not inspect saved task writes or replay a historical
checkpoint. Those remain native-only baseline observations. Historical replay
needs a selected `checkpoint_id`, which the default native config allowlist
rejects unless explicitly admitted by the registration. Same-thread null
continuation is not evidence of historical replay, task re-execution or restart
recovery. The optional host staging uses the same flag. Fresh candidate-wheel
Core Tools evidence is recorded below; Azure remains unverified.

## Stream artifact follow-up

This section records the historical candidate runs. For the later published
`0.17.0` handler verification and current CI roster, see
[current published-wheel status](upstream-compatibility.md#current-published-wheel-status).
That result does not establish published-wheel local-host or Azure verification
for this scenario.

Initial runs recorded 2026-12-04 UTC and reviewed reruns 2026-12-05 UTC after
stream input/resume support merged in #1176:
candidate `azure_functions_langgraph-0.16.0-py3-none-any.whl` built from runtime
source `c84fd9c`, SHA-256
`9892920bce2291c0205e232a7f7f83fbbf4c5ea45e27bcb12cc706b191f07104`.
The unchanged official task/entrypoint was registered directly with
**`native_json=True`**. Both installed-handler and buffered Core Tools comparisons
passed on both resolver-selected lanes:

| Lane | LangGraph / prebuilt / checkpoint / SDK | Invoke and stream result |
| --- | --- | --- |
| Current | `1.2.25` / `1.1.3` / `4.3.2` / `0.4.14` | Five invoke/state/envelope comparisons pass; output versions 1 and 2 scalar input `3` and completed same-thread null continuation match direct values iterators and terminal SSE |
| Minimum LangGraph | `1.0.0` / `1.0.8` / `2.1.2` / `0.2.15` | Same invoke comparisons pass; legacy v1 scalar/continuation streams pass; v2 is unsupported and HTTP 422 is verified, not v2 execution |

Common versions: Python `3.11.15`, langchain-core `1.9.1`, Pydantic `2.14.4`,
azure-functions `1.26.0`, LangSmith `0.16.8`, Core Tools `4.8.0`, Azurite `3.35.0`.
LangChain resolves to `1.5.2` on current and `1.0.2` on minimum. The latter is not
the all-package dependency floor. Exact installed inventories and worker equality
were recorded by the existing certifier; the adapter imported from site-packages.
The five-comparison fingerprint remains
`5389cd5e016703b7c3bca6c148c9794e884781e27745d98d790b365a2564255c`.
Stream diagnostics are separate from that invoke fingerprint: eight comparisons
per transport include missing/both envelope rejection with checked validation
details. Minimum unsupported-version comparisons are explicitly labeled as
rejections and require the version-capability reason, not just any HTTP 422.
The full parsed frame
sequence is compared type-sensitively; a failing-first regression proved that
Python equality previously accepted `6.0` in place of integer `6`.

The initial host run preceded mechanical relocation of diagnostic/transport
helpers and typing cleanup. Review then tightened terminal framing and separated
upstream capability inspection from adapter admission; the revised host rerun is
rerun passed on both lanes with the same archive (current ports `24514`/`24614`,
minimum `24714`/`24814`; reports under `.evidence-current-reviewed/` and
`.evidence-minimum-reviewed/`). Final December 5 reruns after the frame-separator
and rejection-reason corrections also passed: current ports `24914`/`25014`,
minimum `25114`/`25214`, reports `.evidence-current-final/` and
`.evidence-minimum-final/`. No runtime package code changed. The selected workflow has
**no interrupt**: explicit null is completed same-thread continuation, not interrupt
resume. Native task writes/history/replay remain native-only observations. Hosted
historical checkpoint replay, task-write inspection, re-execution and restart
recovery are not claimed. No upstream/host mismatch was observed within the
supported scoped stream contract; the minimum version rejection is explicit.
Subsequent harness review separates upstream signature capability from hosted
execution in version diagnostics: `executed` requires both scalar and continuation
streams to match their complete native traces. A regressed adapter rejecting all
version 2 calls records hosted failure, not execution. This correction was tested
with injected adapter admission failure, not a new Core Tools run.

Use the reproduction command below with this wheel and a fresh output root.
Recorded ports were `24114`/`24214` (current) and `24314`/`24414` (minimum), with
Functional API selected first. The runner stopped its owned process groups and
removed temporary keys/logs/storage. Local `.evidence-current/` and
`.evidence-minimum/` reports are temporary, not published evidence archives.
**Published-wheel: not run in this candidate session** (no newly certified index artifact).
**Azure: not run, no authorization.** Historical published failures below are not
reclassified as current successes.

The initial roster addition under #1111 placed Functional API in the **candidate** CI roster
only (see [testing.md](testing.md#interrupt-contract-split-1160)). It passed invoke
(`native_json=True`) and handler-level stream input/resume on the minimum
(LangGraph `1.0.0`, v1; v2 rejected) and current (output versions 1 and 2) candidate
lanes, and on the exact declared dependency floor (LangGraph `1.0.0`,
langchain-core `0.3.67`, SDK `0.2.2`, Pydantic `2.7.4`, azure-functions `1.21.0`)
with Core Tools. The published roster was unchanged at that time: the example pin
resolved to `0.14.2`, which lacks the `native_json` registration opt-in, so it
reported `blocked: installed wheel lacks native_json registration`. #1120 is
historical closed work.

## Candidate local-host evidence, 2026-12-04

`make build` on main `ec1f614` produced
`azure_functions_langgraph-0.16.0-py3-none-any.whl`, SHA-256
`cbbaeec6431852944b0f3b4ab3a16f217123a00661c945a8c17bfd16316f5b5e`.
This is a locally built candidate, **not a newly tested published wheel**.
Both native-versus-installed-handler and native-versus-Core-Tools comparisons
passed in fresh environments for each lane:

| Lane | LangGraph / prebuilt / checkpoint / SDK | Hosted observations |
| --- | --- | --- |
| minimum | `1.0.0` / `1.0.8` / `2.1.2` / `0.2.15` | input `3` gives `6`; same-thread null continuation gives `6`; state values `6`; missing/both envelope keys rejected with 422; command-only control accepted |
| current | `1.2.25` / `1.1.3` / `4.3.2` / `0.4.14` | Same observations; all five comparisons pass |

Both used Python `3.11.15`, langchain-core `1.9.0`, Pydantic `2.14.4`,
azure-functions `1.26.0`, Core Tools `4.8.0`, and Azurite `3.35.0`.
The minimum lane pins LangGraph/prebuilt, **not all dependency floors**.
Native and hosted comparison fingerprints in both lanes were
`5389cd5e016703b7c3bca6c148c9794e884781e27745d98d790b365a2564255c`.
Worker inventories matched the native environments; adapter imports resolved
from installed site-packages. Keyless/wrong-key `/stream` calls were refused;
this auth probe does not test invoke/state refusal. The existing
runner stopped its owned process groups and removed temporary keys/logs/storage.

Reproduce the two-case run with the actual wheel and free loopback ports.
Use a fresh output root: the certifier deletes existing parity reports before
execution, so reusing the original evidence directories can erase their reports.
The wheel selection below requires exactly one candidate wheel in `dist/`;
move any older wheels elsewhere first.

```bash
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
OUTPUT_ROOT=$(mktemp -d /tmp/parity-1114-rerun.XXXXXX) || exit 1
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --dependencies current --examples official_langgraph_interrupt official_langgraph_functional --local-host --host-port 17714 --storage-port 18140 --output-dir $OUTPUT_ROOT/current" && \
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --dependencies minimum --examples official_langgraph_functional official_langgraph_interrupt --local-host --host-port 17724 --storage-port 18150 --output-dir $OUTPUT_ROOT/minimum"
```

Current exited zero. Minimum exited nonzero **because interrupt/resume is blocked**,
not because Functional API failed. Its summary retains Functional API as
`local-host verified` and interrupt/resume as `blocked`; see the
[interrupt evidence](testing.md#official-interrupt-and-resume-local-findings) and
[focused minimum-driver blocker](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1160).
That earlier change left the explicit CI parity roster unchanged. Functional API
itself passed both lanes and was subsequently added to the candidate roster (above); the
interrupt blocker was an invoke-versus-v3 coupling that the
[contract split](testing.md#interrupt-contract-split-1160) removed.

The original reports remain locally in `/tmp/opencode/parity-1114-current/` and
`/tmp/opencode/parity-1114-minimum/`, separate from the fresh rerun directories.
Each stores reports under
`official_langgraph_functional/{parity.json,local-host.json,wheel-identity.json,installed-versions.txt}`,
with `parity-summary.json` at the output root. These temporary paths are not
immutable hosted artifacts; this checked-in record preserves the scoped outcome
and wheel/comparison identities. Tests were subsequently installed into those
environments, after the certification inventories had been captured.
Existing corruption/aggregate tests in `test_parity_functional_task.py`,
`test_parity_interrupt_resume.py` and `test_shared_parity.py` passed against the
installed candidate with `src/` excluded: **105 passed** on current;
**90 passed, 15 capability skips** on minimum. Skips are not interrupt parity.
The negatives reject permissive envelopes, corrupted interrupt values/IDs and
saved interrupt state, and missing comparisons. The Functional API mismatch
fixture corrupts scalar/state and envelope responses together, so its aggregate
failure does not independently prove scalar/state corruption detection. Report validation
is not attestation against invented comparison flags/fingerprints; see the
[interrupt harness limits](testing.md#official-interrupt-and-resume-local-findings).
No new test or policy exception was needed.

This advances only the **candidate local-host** level. Hosted historical checkpoint
replay, task-write/history inspection, restart recovery, published-wheel success
and Azure are not established by this dated run. Native-only replay observations are not hosted replay.

## Historical reproduction before the opt-in

Native `my_workflow.invoke(3, {'configurable': {'thread_id': 'workflow-1'}})`
returns `6`. The task's saved `__return__` write is `6`, final snapshot values
are scalar `6`, and the input snapshot records `my_workflow` with result `6`.
Replaying the input checkpoint with `invoke(None, snapshot.config)` returns `6`;
continuing the completed checkpoint also returns `6`. A fresh thread has no state.
These observations do not promise exactly-once execution or restart recovery.

Register **that Pregel object directly**:

```python
from azure_functions_langgraph import LangGraphApp
from functional_task import my_workflow

langgraph_app = LangGraphApp()
langgraph_app.register(graph=my_workflow, name="official_functional", native_json=True)
app = langgraph_app.function_app
```

Registration succeeds: this was **not** a protocol/type rejection. Without the
new flag (including the historical wheels), the following mismatches apply:

| Probe | Native | Registered handler / local host |
| --- | --- | --- |
| Invoke input `3` with thread config | `6` | HTTP 422, `detail=[{"loc":["input"],"type":"dict_type"}]` |
| Replay with null input and thread config | `6` | HTTP 422, same `dict_type` validation |
| State after separate native-only preseed | scalar `6` | HTTP 200, `values={}` |
| Hosted task result and checkpoint replay | expected `6` | blocked before graph execution; no parity claim |

`InvokeRequest.input` requires a dictionary, so scalar and null requests never
reach the workflow. The state handler replaces non-dictionary snapshot values
with `{}`, losing the scalar. To observe this second mismatch without changing
graph logic, both handler and host fixtures invoke the original workflow natively
once on **a separate `functional-state-probe` thread** before registration.
That is diagnostic seeding, **not** a hosted invoke success or persistence proof.
The state request is `GET /api/graphs/official_functional/threads/functional-state-probe/state`.

The selected workflow has **no interrupt**; interrupt/resume is not applicable.
No interrupt was inserted to manufacture additional coverage. No checkpointer,
scalar input, task, entrypoint or adapter implementation was rewritten to pass.

## Run with installed published and candidate wheels

```bash
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
OUTPUT_ROOT=$(mktemp -d /tmp/functional-rerun.XXXXXX) || exit 1
make certify-examples-published \
  CERTIFY_ARGS="--parity --examples official_langgraph_functional --local-host --host-port 7775 --storage-port 17750 --output-dir $OUTPUT_ROOT/published"
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --examples official_langgraph_functional --local-host --host-port 7775 --storage-port 17750 --output-dir $OUTPUT_ROOT/candidate"
```

Use the sole wheel from `make build` as above; move older wheels out of `dist/`
first. These fresh output directories preserve the historical evidence below.
Omit `--local-host` for the cheaper
native/registered-handler comparison. Published wheels lacking `native_json` use
their legacy registration and record blocked evidence rather than aborting on an
unsupported keyword; historical reports below retain their original findings.
`parity.json`, optional `local-host.json`, resolved package inventories
and `parity-summary.json` record only evidence actually collected. Complete
scalar/state/continuation comparisons plus invalid-envelope rejection are required;
this does not certify hosted task-write inspection or historical checkpoint replay.

The host launcher uses the existing owned-process Core Tools/Azurite lifecycle,
function-key refusal checks, installed-worker inventory comparison and cleanup.
No Azure level or original-provider parity is implied by these local checks.

## Historical local evidence

On 2026-12-02 (UTC reported by the host), both **published 0.14.2** and the
**candidate 0.15.0 wheel** reproduced every mismatch above at registered-handler
and real Core Tools levels. Both commands exited nonzero with the expected
`parity evidence incomplete` error after writing both reports. Native invoke,
saved task result, scalar state, input-checkpoint replay and completed continuation
were all `6`. All four hosted comparison flags remain false; both summary rows
are `blocked`, never local-host verified.

Resolved versions in both environments: Python **3.11.15**, LangGraph **1.2.25**,
langgraph-checkpoint **4.3.2**, langchain-core **1.8.5**, Azure Functions **1.26.0**,
Pydantic **2.14.4**; Core Tools **4.8.0**, Azurite **3.35.0**. The host worker
inventory matched its native interpreter and confirmed the adapter in
site-packages. Keyless/wrong-key invokes were refused. Owned process groups and
temporary keys/logs/storage were cleaned on context exit. The published run used
host/storage ports **7775/17750**; the simultaneous candidate run used
**7776/17760**.

The native fingerprint was
`e5635d405d87780be60732d88152499ba59eb1718a5ca2bd798e9d12c224c41d`;
the hosted fingerprint was
`013ac10c8177957c23d13a804659f6a9142d56d8a4a73afc7434778c631c837d`
in both lanes. Full inventories and synthetic diagnostic observations were
retained locally under `/tmp/opencode/functional-published/` and
`/tmp/opencode/functional-candidate/`; these temporary paths are not permanent
published artifacts. The reproduction, fixture, negative tests and scoped result
record above are the checked-in evidence. No successful hosted execution,
interrupt handling, restart recovery or Azure certification is claimed.
