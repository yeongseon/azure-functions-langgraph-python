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
recovery. The optional host staging uses the same flag, but no fresh installed-wheel
Core Tools or Azure result is claimed by this source change.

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
make build
make certify-examples-published \
  CERTIFY_ARGS='--parity --examples official_langgraph_functional --local-host --host-port 7775 --storage-port 17750 --output-dir /tmp/opencode/functional-published'
make certify-examples-candidate WHEEL=dist/azure_functions_langgraph-0.15.0-py3-none-any.whl \
  CERTIFY_ARGS='--parity --examples official_langgraph_functional --local-host --host-port 7775 --storage-port 17750 --output-dir /tmp/opencode/functional-candidate'
```

Use the actual wheel from `make build`. Omit `--local-host` for the cheaper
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
