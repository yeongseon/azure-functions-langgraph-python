# Official streaming parity (local only)

The `streaming-updates` manifest case selects the official deterministic
`refine_topic -> generate_joke` graph and **updates / version="v2"** driver for
candidate certification. Published-wheel onboarding uses an explicitly separate
**updates / version="v1"** contract on both dependency lanes, not a v2 fallback.
Its source and MIT license were fetched at the manifest's immutable docs commit
`e54c90a1e8f39064161d9ccffe17eda0e5585d40`. The retained Python fence is
`scripts/upstream_baselines/streaming_updates.txt`; nodes, edges, schema and
compile are unchanged. Only the driver moves into the probe and Azure app
registration is added. There is **no model/backend to substitute** here: this
is not fake-model or original-provider parity.

## Repeat locally

Use the wheel emitted by `make build`:

```bash
make build || exit 1
set -- dist/azure_functions_langgraph-*-py3-none-any.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || exit 1
WHEEL="$1"
OUTPUT_ROOT=$(mktemp -d /tmp/streaming-parity-rerun.XXXXXX) || exit 1
make certify-examples-candidate WHEEL="$WHEEL" \
  CERTIFY_ARGS="--parity --examples official_langgraph_streaming --local-host --host-port 17571 --storage-port 18500 --output-dir $OUTPUT_ROOT"
```

Use the sole wheel from `make build` as above; move older wheels out of `dist/`
first. The fresh output directory preserves existing reports.
Omit `--local-host` for independent native graphs versus both registered handlers.
The published lane also accepts this selection, but requests v1 explicitly. The streaming extension
is installed in addition to the basic example's dependencies; inventories retain
the exact resolution. The host requires Core Tools, Azurite, the streaming extra,
and `PYTHON_ENABLE_INIT_INDEXING=1` for the true-streaming app, as described in
the [true-streaming example](https://github.com/yeongseon/azure-functions-langgraph-python/tree/main/examples/true_streaming_agent).
The launcher owns its processes, temporary storage, keys and discarded raw logs.

## What is compared

| Surface | Compared contract | Delivery |
| --- | --- | --- |
| Native `graph.stream` | Candidate: full v2 `StreamPart` payloads (type `updates`, namespace, node delta). Published: v1 node-update dictionaries | Python iterator, not HTTP |
| Classic `LangGraphApp` | `event: data` containing those payloads, then `event: end` with `{}` | **Buffered SSE**, not incremental |
| Experimental `StreamingLangGraphApp` | Same payloads and ordering, same terminal framing | **True HTTP streaming**, checked independently |

Success is exactly `refine_topic` with `ice cream and cats`, then `generate_joke`
with `This is a joke about ice cream and cats`, followed by one end frame.
For `topic=7`, the unchanged first node raises native `TypeError`; hosted HTTP
starts at 200 and emits a sanitized `error` then `end`. Only `request_id` is
removed after requiring its presence. Native exhaustion/exception is deliberately
mapped to this documented framing; native LangGraph does not emit SSE end/error
frames. Arbitrary exceptions are not swallowed into a matching native error.

The fast graph alone cannot prove flushing. A **separate callback-gated graph
registration** blocks entry into the second node until the client releases it
through a local control route. The true-streaming client must receive its first
data frame while that gate is held. Classic buffered SSE must not deliver before
release. Both then finish and retain end framing. The client reads HTTP lines
incrementally, never `response.read()` for this proof. Timeouts bound failure;
there are no sleeps or artificial delays in upstream nodes. This is a causal
delivery proof, not a latency benchmark or production throughput claim.

The report requires `parity.json`, `local-host.json` **and**
`local-host-true.json` when the host is requested, distinct transport labels,
complete passing comparisons and matching native/hosted fingerprints. Published
reports must pass updates/v1, success/error/end framing and HTTP v3 rejection on
both registered handlers; requested hosts must also pass their delivery probes.
An empty, skipped or blocked published stream is never accepted. Both artifact
lanes retain the deterministic Send comparison (outputs, reducer multiplicity,
state and causal order); no Send case needs multi-mode or resume support.

For candidates on minimum LangGraph 1.0.0, the aggregate accepts only the exact
probe-backed **blocked updates/v2** report in all three files; both host reports
must separately pass `legacy_v1_delivery`. This is accepted blocker accounting,
not passing v2 parity. Candidate reports additionally require every supplemental
implicit/v1 scenario, explicit v2 rejection, and v3 rejection on both transports.
Current candidate reports also require the supplemental v2 scenarios. Published
reports do not certify v2, multi-mode, message/subgraph or stream-resume contracts.
The candidate minimum blocker must record successful HTTP v2 rejection:
`http_v2_rejection` contains separate `buffered` and `true` results in the handler
report, and a `hosted` result in each host report. Native lack of v2 support never
permits skipping HTTP execution or accepting a silently downgraded response.
Missing, malformed, incomplete, reordered, changed or failed evidence never passes.
Tests mutate event names, payloads, ordering, errors, terminal/missing frames and
unterminated trailing frames, including partial frames after a valid end.

Supplemental expectations come from the nested fixture, independently of matching
native/HTTP traces: requested modes must be present where the graph emits them,
child namespaces must survive when subgraphs are enabled, and message scenarios
must retain both split tool-call chunks. The custom writer is in the child, so an
unbound request without `subgraphs` exposes only the parent update, not custom
events. Explicit v2 requires `type/ns/data` envelopes even if both traces regress
to the same legacy shape. These fake-model checks are not provider or tool execution.

## Unsupported and not covered

`version="v2"` on `stream` is **not** `astream_events`/`stream_events` v3.
The hosted request contract rejects `version="v3"` with HTTP 422. No event API
is replaced with invoke, and invoke is never called by this case. Older
LangGraph without explicit stream-version support blocks candidate v2, not
silently substitutes v1. Published v1 inputs are recorded and cannot satisfy
candidate aggregation, even if the artifact-lane label is changed. Other modes, tokens, namespaces/subgraphs,
provider events and checkpoint/restart behavior are not inferred from updates.

**Azure: not covered: no authorization.** No Azure deployment, provider request,
credential or paid service was used. Disconnect/cancellation is **not covered**;
[the contributor-reserved cancellation issue](https://github.com/yeongseon/azure-functions-langgraph-python/issues/818)
remains separate and untouched. No transport redesign or support-tier promotion.

## Recorded local evidence

The published onboarding reproduction resolved adapter **0.14.2**, not 0.16.0.
Its minimum LangGraph run failed the candidate-era v2 rejection requirement on
both handlers; Basic, calculator and Send already passed. The corrected minimum
and current four-case published runs pass with explicit v1 streaming inputs.
Published local-host reruns also pass both streaming delivery probes and buffered
Send on both dependency lanes. These installed-wheel handler and Core Tools runs
are not candidate v2 or Azure certification.

The [candidate 0.16.0 record](testing.md#streaming-and-send-candidate-evidence-2026-12-05)
is the current recorded evidence for streaming and Send. It distinguishes current
v2 parity from minimum blocked-v2 reports and separate v1 delivery; it does not
certify later harness edits without rerunning them.

Historical baseline only: on 2026-12-03, candidate wheel **0.15.0**, Python **3.11.15**, Core Tools
**4.8.0**, Azurite **3.35.0** passed both real local hosts (ports
17571 and 18500–18502). Native and worker dependency inventories matched,
and the worker proved its adapter import resolved from site-packages.
Both hosts passed success/error payload ordering, terminal framing, v3 rejection,
missing/wrong key rejection and the separate causal delivery gates.
Machine reports are retained locally at `/tmp/opencode/streaming-1116-buffered.json`
and `/tmp/opencode/streaming-1116-true.json`; these local paths are not permanent
public artifacts or Azure certification. Re-run the command above for current
candidate evidence rather than inheriting this historical status.
