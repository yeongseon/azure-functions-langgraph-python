# Unified Blob checkpoint fencing (proposed decision)

> **Status (2026-12-16): proposed; minimal-layout comparison underway, final ADR pending.** Prepared
> on 2026-12-03 against `main` at `5443fcd`. This record addresses the design in
> [storage-level fencing with a unified checkpoint format](https://github.com/yeongseon/azure-functions-langgraph-python/issues/989).
> It does not implement a format, authorize migration, change defaults, or certify
> Azure. The parent remains an umbrella until its children are accepted or
> explicitly deferred. Review of this document is not approval to deploy it.

## 2026-12-16 scope decision and first offline comparison

The maintainer reopened the earlier manifest direction in #989 to select the
smallest safe implementation. **Only offline comparison is active.** Existing
V1, public APIs, current defaults and the opt-in Experimental Durable
create/poll/cancel and single graph-running Activity are unchanged. Do not add
Durable Entity, another orchestration runtime, a mandatory Durable dependency,
or generalized persistence infrastructure. The detailed protocol below is a
historical candidate/specification of safety constraints, not an instruction to
implement every feature. Paged indexes, a durable operation journal, advanced
retention/GC and migration are deferred unless evidence requires them; bounded
capacity, original ownership, reader visibility and explicit unknown outcomes
remain mandatory for the selected support scope. Any unsupported mutation must
fail closed. Select only one canonical target in a later explicit ADR.

The [December 14 real-service primitive probe](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1098#issuecomment-7704395158)
reported 60/60 sync/async checks passing on one real Azure Storage deployment,
not on either checkpoint implementation. Reuse it; no new cloud work authorized.
The following additional comparison reused `tools/blob_fencing_probe.py`'s
`Ops`, budget, SDK and endpoint on a disposable **local Azurite 3.35.0**, REST
2025-07-05, Python 3.12.16, azure-storage-blob 12.28.0, azure-core 1.41.0,
aiohttp 3.14.5, base `32a4580`. It is a small synthetic layout probe, not
LangGraph's BaseCheckpointSaver, migration, complete recovery implementation,
Azure Storage proof, nor a production benchmark. The probe creates only random
local containers, deletes them in a finally block, and has no Azure target.

Reproduce with the existing probe requirements and existing local emulator
instructions (port 10000); then run from the repository root:

```sh
python tools/compare_minimal_blob_layouts.py
```

The models put a checkpoint and a separate pending batch per round, with three
equally sized JSON string entries per completed round (checkpoint, ordinary
pending slot, mapped pending slot). The whole-state model replaces the leased
state blob; the flat model stages create-only payloads and conditionally replaces
one flat mapping on the leased authority. Both enforce the same experimental
256 KiB **authority** cap (not a production choice or aggregate flat storage cap).
The eight named observations passed in each of the two layouts and each of the
two SDK modes (32/32, exit 0). They include immediate stale lease rejection after
successor grant **before its first write** with the old ETag still current,
same-owner stale ETag refusal, uncommitted data invisibility, modeled pending
first-wins/mapped overwrite and namespace history, latest receipt observation,
identifying the later-revision ambiguity, separate threads, and cap refusal.
The toy last receipt is **not** a recovery API: it cannot prove an older commit
after another accepted revision, and no automatic replay is implemented.

| Requested rounds / bytes per entry | Layout | Completed pairs | Mutation SDK GET / PUT | Mutation write-body bytes | Largest authority bytes | Full logical read GET |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 4 / 256 | Whole | 4 | 8 / 8 | 14,684 | 3,358 | 1 |
| 4 / 256 | Flat | 4 | 8 / 20 | 6,244 | 694 | 13 |
| 32 / 1024 | Whole | 32 | 64 / 64 | 3,247,886 | 100,435 | 1 |
| 32 / 1024 | Flat | 32 | 64 / 160 | 274,960 | 5,461 | 97 |
| 32 / 8192 | Whole | 10 (cap reached; 1 extra checkpoint committed) | 22 / 21 | 2,801,407 | 254,647 | 1 |
| 32 / 8192 | Flat | 32 | 64 / 160 | 963,088 | 5,461 | 97 |

Both sync and native async yielded the same counts/bytes. Counts are successful
SDK calls in the mutation loop (GET includes the read preceding a refused
operation); exclude init, renew, container and verification calls, and do not
count SDK retries/transport requests. Full logical read is all entries, not a
latest-checkpoint query. One local timing sample is printed per row; it is not
a cloud latency, throughput, cost or statistically reliable speed measurement.
The #860/#1037 V1 benchmark uses a different workload, so the tool also runs the
same rounds through `AzureBlobCheckpointSaver` (2026-12-24, Azurite 3.38.0,
azure-storage-blob 12.31.1, azure-core 1.41.0, langgraph-checkpoint 4.4.2,
base `503ab0a`). V1 counts are HTTP requests and body bytes at the transport;
the candidate counts above are SDK calls, one request each at these sizes.

| Requested rounds / bytes per entry | V1 mutation GET / HEAD / PUT / LIST | V1 mutation write-body bytes | V1 full read GET / LIST |
| --- | ---: | ---: | ---: |
| 4 / 256 | 4 / 2 / 28 / 2 | 4,376 | 20 / 6 |
| 32 / 1024 | 32 / 30 / 224 / 2 | 108,736 | 160 / 34 |
| 32 / 8192 | 32 / 30 / 224 / 2 | 796,864 | 160 / 34 |

Sync and async again match. The candidate entries are toy strings without
serialized checkpoint metadata, so their byte counts favor the candidates.

**Provisional interpretation**: the whole state option has the fewest calls, but
rewrites accumulated data (3.5 to 30 times V1's write bytes at 32 rounds) and
reaches the test cap after 10 rounds at 8 KiB. The flat layout needs fewer
mutation requests and full-read requests than V1 in the 32-round rows, and
writes 2.5 times V1's bytes at 1 KiB and 1.2 times at 8 KiB, because every
publication rewrites the manifest. It is the stronger preliminary candidate,
not a final selection. Its authority grew to 5,461 bytes for 32 synthetic rounds. A round is not a
conversation turn, so these rows say nothing about how long a thread can be; see
the model below. First check the smallest flat representation
with realistic LangGraph serialization, latest/by-ID/list access, pending writes
before checkpoint creation, partial failures, concurrent same-owner submissions,
acquisition loss/ambiguous responses, hard total bytes and entry limits, and
sync/async parity. The cap refusal above can occur between the two independent
mutations; do not claim graph-run atomicity. Require a defensible bounded
recovery policy and no blind replay before choosing a production layout. If the bounded options cannot satisfy the
core contract, defer strict fencing instead of automatically expanding this
project into a general-purpose database. No production implementation, format,
default, release, new workflow, or further Azure spend is approved by this result.

### Thread length under a manifest cap (model, not a measurement of a saver)

The 256 KiB cap is an experiment constant, not an Azure Blob limit. It bounds
only the flat manifest (one entry per checkpoint, changed channel and pending
write slot), not the message text held in staged objects. Turns at the cap scale
about linearly with the chosen cap and depend mostly on the graph, durability
mode and key encoding, which are assumptions.

The figures below come from recording `InMemorySaver` calls over 20 turns
(2026-12-25, `langgraph` 1.3.6, `langgraph-checkpoint` 4.4.2, Python 3.11) with a
toy agent/tool graph, then sizing a JSON manifest and extrapolating linearly.
"Loops" are sequential agent-to-tool cycles per turn; "interrupt" adds one
interrupt and resume to every turn.

| Loops / interrupt | `durability` | V1-shaped keys | Longer, thread-scoped object names | Hypothetical short keys |
| --- | --- | ---: | ---: | ---: |
| 0 / no | `async` | 193 | 128 | 436 |
| 1 / no | `async` | 94 | 63 | 218 |
| 1 / yes | `async` | 69 | 46 | 163 |
| 4 / no | `async` | 37 | 25 | 87 |
| 4 / yes | `async` | 32 | 22 | 77 |
| 1 / yes | `exit` | 260 | 172 | 582 |
| 4 / yes | `exit` | 260 | 172 | 582 |

An earlier estimate of 47 to 73 turns used a different toy graph (one or four
**parallel** tool nodes, an interrupt on every turn, `async`, V1-shaped keys).
It reproduces (47 and 72) but is one scenario, not a range for real
conversations. `async` is LangGraph's default; `exit` writes far less but keeps
no intermediate checkpoints if a run is cut short, so it is not a free remedy.
No real model, application state or production traffic was sampled.

Independently of the layout, a `messages` channel is serialized again each time
it changes, so total stored bytes grow faster than linearly with thread length
(about 10.8 MB of serialized values after 20 turns with four loops and 300-byte
messages). The manifest cap does not bound that.

## Proposed decision and scope

> Original manifest proposal: conditional on the revised ADR and bounded scope above.

Develop the feasibility proof for **one canonical versioned format, one shared
checkpoint engine, and one publication authority per physical storage scope and
thread, covering every namespace**. Stage immutable objects, then publish their
membership by replacing a small authority blob with both its original acquisition's
lease ID and its expected ETag. All reads and logical maintenance use that authority.
There is no permanent Standard/Fenced saver split and no unfenced target policy in
this proposal. Legacy compatibility is a temporary, isolated path, not a second
target architecture.

Prefer explicit whole-invocation ownership for direct callers as well as adapters;
do not automatically acquire inside `put` or retry a stale invocation under a new
owner. Start with offline, quiescent physical garbage collection (GC). Choose an
isolated destination container for migration rather than converting in place.
These choices favor an understandable safety boundary over transparent upgrade,
online reclamation, or the lowest request count. The maintainer must accept their
compatibility and operational costs before implementation.

This page follows the repository's standalone decision-page convention, as in
[API boundary](api-boundary.md). The earlier
[fencing evaluation](blob-fencing-evaluation.md), added by `7776a5b` with one
navigation entry, remains historical evidence. Its recommendation to defer a
redesigned authority was not an accepted implementation decision. The issue now
requests this stronger design and its feasibility gates.

## Current format and evidence boundary

Here **legacy V1** means the existing layout as a whole; only its `latest.json`
has an adapter version today. It is not the LangGraph checkpoint payload's `v`.
The [current format inventory](blob-checkpoint-format.md) is canonical for shipped
behavior. Source paths below are relative to `src/azure_functions_langgraph/` at
the revision above, not claims about a candidate implementation.

| Current mechanism | Verified source or existing test | Guarantee and limitation |
| --- | --- | --- |
| Percent-encoded `threads/{thread}/ns/{namespace}/checkpoints/{id}/checkpoint.bin`, sibling `metadata.bin`, shared `values/{channel}/{version}.bin`, task/index write slots | `checkpointers/_blob_layout.py`, `checkpointers/azure_blob.py`, `tests/test_blob_format_compat.py` | LangGraph serializer bytes/tags, parent IDs, empty values and subgraph namespaces are retained. Ordinary data uploads overwrite; these are not immutable versions. |
| Dirty hint → channel values → metadata → checkpoint marker → clean hint | `put`, `aput`, `_blob_storage.py` | For a fresh ID under single-writer exclusion, the marker makes the checkpoint discoverable. Failure before it can leave staging; failure after it can leave a committed checkpoint despite a failed call. Same-ID/shared-value overwrites can already affect existing data before the marker. |
| Hint body and ETag fetched together; conditional dirty and clean publication | [overlap detection](https://github.com/yeongseon/azure-functions-langgraph-python/pull/1037), commit `699109f` | Initial conflict precedes data uploads. Final conflict follows marker publication; conditional dirty invalidation is attempted, not atomic rollback. Failed invalidation or process exit can leave a stale clean hint. |
| Concurrent hint regression characterization corrected | [latest-hint regression follow-up](https://github.com/yeongseon/azure-functions-langgraph-python/pull/1106), commit `135cab8` | This tests/docs change preserves the single-writer contract, expects the overlap error, and tests successful invalidation and failed clean uploads in sync/async paths. It does not add fencing or guarantee two successful writers. |
| Latest uses a usable clean hint; explicit ID and list discover markers independently | `get_tuple`, `list`, `_list_checkpoint_ids` | Rejecting a hint cannot hide a stale writer's committed marker. Latest means greatest committed checkpoint ID in a namespace, not latest wall-clock completion. |
| Legacy writer commits then dies without replacing a newer clean hint | Strict expected failure `test_old_writer_crash_after_commit_does_not_hide_committed_checkpoint` | Unqualified reads can stay old while list/by-ID see the newer marker. Preserve this expected failure and released fixtures until a reviewed replacement; mixed writers are unsupported. |
| Ordinary pending slots create once; `WRITES_IDX_MAP` special slots overwrite | `put_writes`, `aput_writes`, `tests/test_blob_pending_write_order.py` | First-write-wins for ordinary slots, mapped overwrite for special slots, replay sorted by task path, task ID and numeric index. A partial batch can persist. Create-only does not establish ownership. |
| Lock scope derives from account/container and thread, across graph names and namespaces | `lock_scope_identity`, `locks/_scope.py` | Shared clients must resolve the same physical scope. A custom saver without an identity falls back to graph-name scope; that is not acceptable proof for the proposed authority. |
| Separate marker lease; acquisition-bound local guard | `locks/azure_blob.py`, `locks/guard.py`, native `_handlers.py` acquire/run/release flow | Guard is optional and off by default. It rejects after detected loss, release, close or supersession. Neither a guard check nor a post-run check is atomic with a storage upload. |
| Deletion/retention outside the write guard; orphan collection rechecks survivors and uses an age grace | Maintenance methods in `checkpointers/azure_blob.py` | These are not reader pins, a multi-blob transaction, or protection from indefinitely paused readers/writers. |

The root cause spans invocation ownership, saver publication, and reader discovery:
native handlers bind the acquired token into execution configuration, but saver
uploads do not carry that lease and readers do not require an ownership-checked
commit record. Fixing only one upload, or adding an epoch to payload metadata,
would leave pending writes, explicit reads or maintenance outside the guarantee.
The current sync/native-async implementations mirror their logic; async without
an aio client delegates to sync in an executor. There is **no shipped checkpoint
manifest authority** in these modules.

### What existing experiments actually establish

- [Recorded storage fault follow-up](testing.md#real-azure-fault-follow-up-2026-11-24-860-still-partial)
  and `tests/integration/test_blob_live_faults.py` exercise a real marker break,
  successor acquisition, and stale writes **after local loss detection**: guard-off
  accepts, guard-on rejects. They do not prove the pre-detection or check/upload
  windows for this proposed authority.
- The [Flex reference](production-reference.md) is a separate historical
  deployment with the guard off, not a fenced deployment, long-run guarantee, or
  scale-out certificate. Keep its dated evidence unchanged.
- The earlier issue comment reports Azurite 3.35.0: nine passes, one failure,
  zero skips. A lease-conditioned PUT to a nonexistent blob unexpectedly succeeded
  at REST `2023-11-03`; the failed assertion was retained. This is reported emulator
  evidence, not rerun evidence or Azure behavior.
- Published-release fixtures cover `0.8.2`, `0.9.4`, `0.12.2`, `0.13.0`, and the
  recorded current writer in memory. Reverse reads were only probed, not promised.
  None is a new-format fixture or proof of this design.

## Safety model and service assumptions

**Logical publication** is acceptance of an authority update. **Physical upload**
is merely storing bytes. Stale workers may upload unreachable staging; that must
never make a checkpoint or pending write visible, change a committed dependency,
or authorize deletion. No checkpoint protocol makes graph execution or external
tools, models, queues and APIs exactly once.

The candidate assumes cooperating library clients, authenticated access to the
same primary Blob endpoint, stable storage identity, nonreused acquisition IDs,
and no out-of-protocol mutation of authority or referenced objects. It does not
isolate an arbitrary privileged storage writer: Azure does not compare an epoch
inside JSON, an authorized actor can break a lease, and a blob lease does not
prevent container deletion. RBAC, credential isolation, backups and authorization
remain separate controls. Secondary reads, account failover, restoration over an
active authority, and arbitrary admin edits are outside the initial proof.

Official [Lease Blob](https://learn.microsoft.com/en-us/rest/api/storageservices/lease-blob),
[Put Blob](https://learn.microsoft.com/en-us/rest/api/storageservices/put-blob),
[conditional headers](https://learn.microsoft.com/en-us/rest/api/storageservices/specifying-conditional-headers-for-blob-service-operations)
and [concurrency guidance](https://learn.microsoft.com/en-us/azure/storage/blobs/concurrency-manage)
are the service basis, not executed proof. Lease states and expired renewal were
checked against Microsoft documentation on 2026-12-03, including Context7's Azure
Storage documentation. Exact SDK/header/error behavior remains a service-proof gate.

| Invariant | Required enforcement |
| --- | --- |
| One authority covers all mutations of a physical thread | Resolve the account/endpoint/container and thread once, independent of graph registration and namespace. Bind the exact authority resource and thread incarnation into every trusted handle. Reject unresolved identity and mismatched sync/aio clients. |
| A superseded owner cannot publish, even before local loss detection | Every authority replacement carries the original lease ID **and** `If-Match` for its base ETag. The lease is on this authority, not a separate marker. No refresh from a current-owner registry and no implicit acquisition. |
| Readers never promote staging | Latest, by-ID, list, namespaces, parent reconstruction, values and pending writes follow one acquired committed root. No fallback scan for payload markers in the canonical format. |
| Accepted dependencies never change in place | Stage new objects with conditional creation; unique physical names and verified digest/type/length references. Mapped overwrites change membership references, never old bytes. |
| A reported error is not necessarily noncommit | Publish operation identity and receipt atomically with the membership change; reconcile uncertain outcomes before replay or reclamation. |
| Logical retirement does not invalidate existing readers | Retain old dependencies until all affected readers and requests are excluded by the physical-GC boundary. |
| Epoch and revision cannot roll back in a storage scope | Persist increments under authority lease plus ETag, retain authority through deletion, reject overflow and stale incarnation. Backups restore into an isolated scope, never overwrite active fencing state. |

### Expiry, breaking and takeover are different boundaries

An active lease with the matching ID permits a conditioned write if its ETag also
matches. A supplied expired or broken lease ID is rejected while in that state.
However, Azure permits **renewal of an expired lease** if the blob has not been
modified or leased again. Such renewal can make the same acquisition valid again
before takeover; nominal expiry is not permanent revocation. The engine may renew
an uncertain original lease, but must never resurrect a handle marked lost or
closed, change its lease ID, or acquire a replacement for the old invocation.

During a nonzero **breaking** interval, Azure still allows writes with the matching
lease ID; renewal is not allowed. Break initiation is not an instantaneous fence.
After break completion the old ID cannot publish. The decisive supersession
boundary is **Azure granting a successor a fresh lease on the same authority**:
predecessor publications must fail from that point, including the interval before
the successor persists its epoch. Acquisition/renewal alone do not change an ETag.
Using ETag alone would therefore miss that interval. A write linearized before
takeover may succeed even if its response arrives afterward.

This is a conditional safety argument from the documented resource-local lease
and ETag semantics. The independent-process Azure proof must confirm these exact
boundaries; no claim of irrevocable fencing at a local clock deadline is made.

## Canonical storage contract (not implemented)

Use adapter envelope `format_version: 2` as the **proposed** target identifier,
distinct from both legacy hint version 1 and LangGraph's serializer schema.
Exact byte encoding, limits and public option names must be frozen with fixtures
in the engine work; the following defines required logical fields and semantics.
JSON control envelopes have strict known versions, field types and bounded size;
opaque serialized payloads preserve their serializer tags and bytes.

| Object | Proposed address and contents | Mutation rule |
| --- | --- | --- |
| Authority | `checkpoint-v2/threads/{encoded-thread}/authority.json`; format, scope binding, incarnation, policy `lease-required`, epoch, acquisition ID, revision, lifecycle state, manifest-root reference, receipt-index reference and receipt retention floor | Bootstrap absent authority with create-only empty state, then lease it. Every subsequent replacement uses lease plus ETag. Never delete/recreate it during normal thread deletion. |
| Manifest/index pages | `checkpoint-v2/threads/{encoded-thread}/objects/{incarnation}/{acquisition}/{operation}/{object}`; bounded immutable copy-on-write pages | Create-only. Root references cover namespace index, checkpoint membership, shared value identities, pending slots, retirement cutoffs and retained snapshot roots. No append-only full history embedded in the authority. |
| Checkpoint/metadata/value objects | Same object area; typed bytes plus immutable descriptors with object key, digest, length and serializer tag | Preserve checkpoint ID, parent ID, channel versions and `empty` representation. Physical identity is not the caller's checkpoint ID or channel version, so staging cannot overwrite live bytes. |
| Pending-write objects | Same object area; typed value and channel, task ID, task path, numeric slot descriptor | Only committed slot membership confers visibility; mapped updates reference a new immutable object. |
| Operation receipts | Immutable paged index reachable from authority; operation ID, originating acquisition/incarnation, request digest, committed revision and result descriptor | Receipt and logical effect become reachable in the same authority replacement. Carry receipts through later ownership, mapped overwrites, retention and deletion within the reconciliation window. |

Use reversible percent encoding with explicit segment boundaries, including empty
root namespace, encoded slashes and Unicode. An object reference must stay inside
the bound thread/scope, never an arbitrary URL supplied by a client. Digest
verification covers metadata/type as well as bytes. A duplicate physical create
is reusable only if its descriptor and bytes match; otherwise fail, never overwrite.
Do not reuse a deleted physical key or adopt an unreferenced object from an old
acquisition: this prevents abandoned staging from becoming a later dependency.

Keep the authority small enough for **one Put Blob**, with an enforced size cap
and an SDK path demonstrated not to switch to block upload. Large payloads may
use block staging, but final immutable object creation must also be conditional;
block IDs are operation-specific and a failed finalization is not publication.
The [conditional-operation matrix](https://learn.microsoft.com/en-us/rest/api/storageservices/specifying-conditional-headers-for-blob-service-operations#operations-supporting-conditional-headers)
does not give Put Block the same ETag conditions as Put Block List. Wire-level
proof must cover thresholds, retries and finalization in both SDK clients.

### LangGraph semantics and intentional compatibility decisions

- **Checkpoint identity:** retained `(namespace, checkpoint_id)` plus identical
  typed checkpoint/metadata/value content and logical parent lineage is idempotent;
  reuse the committed physical references for a byte-identical repeat rather than
  compare newly staged object addresses. Different content is
  a conflict, not an in-place overwrite. The same retained `(namespace, channel,
  version)` must not be assigned different typed bytes. This is stricter than V1
  overwrite behavior and needs explicit compatibility classification, especially
  for direct callers and custom serializers. Serialization occurs once per
  operation; nondeterministic serialization cannot be retried with new bytes under
  the same operation identity.
- **Pending slots:** ordinary `(namespace, checkpoint_id, task_id, index >= 0)`
  keeps its first committed value, even when a later batch proposes another value.
  Negative `WRITES_IDX_MAP` slots replace their reference in publication order.
  Apply a batch's slots in input order, then publish the batch atomically. This
  intentionally strengthens V1 partial-batch visibility; it is not a transaction
  spanning `put` and `put_writes`. Writes for a checkpoint not yet materialized
  may have committed slot membership but must not fabricate a tuple. Bound such
  unattached slots and retire them only by an explicit logical maintenance commit.
- **Reads:** latest is the greatest retained checkpoint ID within a namespace,
  not the highest commit revision (a pending-write commit need not advance latest).
  By-ID proves membership first. List preserves decoded thread/namespace traversal
  and descending checkpoint-ID ordering within each namespace, metadata filters,
  exclusive `before`, and `limit`. Pending replay keeps task-path/task-ID/numeric-slot
  ordering. A list over multiple threads takes one snapshot per thread, not an
  account-wide atomic snapshot.
- **Lineage and subgraphs:** namespace is an index key, never an independent
  ownership authority. Preserve parent IDs, branches and cross-namespace graph
  configuration; required channel values remain directly referenced even if a
  parent's tuple was pruned. A pruned parent ID is not permission to resurrect it.
  A missing or corrupt referenced object is an integrity error, not an empty
  value, silently skipped checkpoint or fallback to a previous root.
- **One engine:** shared schema decoding, commit planning, slot rules, conflict
  classification and reconciliation; sync and native aio transport adapters execute
  the same plan. Executor fallback carries the same handle and operation identity.
  There is one serialized mutation lane per acquisition across all three paths,
  including logical maintenance. Parallel nodes may stage concurrently within
  bounded resources, but must derive their publish plan from the current committed
  root when they enter that lane. No synchronous wait may block the aio event loop.
- **Contract audit gate:** integration must audit the full `BaseCheckpointSaver`
  contract over supported dependency versions, not merely copy today's method
  list. Preserve public imports/signatures and serializer payloads where practical;
  reject unsupported capabilities explicitly. Exercise interrupt/resume, updates,
  branching, parallel tasks, subgraphs and completed-task recovery with upstream
  graphs. Identical new-format round trips alone do not prove compatibility.

## Acquisition and commit protocol

### Create and acquire

Bootstrap is allowed only in an explicitly configured new-format destination.
An existing unknown, malformed or differently scoped authority fails closed;
absence must not trigger a legacy fallback or repair. Concurrent empty creation
has one winner. An empty authority has no committed checkpoints and is readable
as empty, not as an instruction to scan staging.

A new invocation proposes a fresh, never-reused lease ID and acquisition ID,
submits **at most one wire Acquire for that proposed lease ID**, acquires a finite
lease **on the authority**, and fetches its body plus ETag from
the primary. Under that lease and ETag it advances the persisted epoch and revision,
records its acquisition ID, and preserves membership/receipts. Only a confirmed
epoch publication produces an active opaque handle containing scope, authority,
incarnation, acquisition ID, epoch and lease ID. The lease ID stays in trusted
memory, never user JSON, checkpoint payloads, logs or durable history.

Disable SDK, transport and application retries of Acquire with the same proposed
ID. Abandon an ambiguous attempt without issuing a handle or using that ID again;
even a delayed successful acquisition must be ignored once abandoned. A later
admitted acquisition uses a fresh ID. Otherwise a delayed duplicate Acquire(A)
could arrive after B takes over, crashes before changing the ETag, and expires;
Azure could grant A again and accept A's queued old-ETag publication. This would
violate the stated takeover fence. The service proof must demonstrate the actual
one-wire-acquire policy and this counterexample under a deliberately faulty retry
policy. An infrastructure layer that can replay Acquire outside this control is
unsupported until equivalent replay prevention is proven. This restriction is
specific to acquisition; original-lease renewal and identical conditioned commit
retries have the different rules described here.

The epoch is an increasing integer across acquisitions of that authority, not a
timestamp or random GUID. Successful acquisition initialization increments it;
failed attempts need not consume an epoch. Lease exclusivity serializes that
increment, while ETag checks avoid lost updates. A finite integer encoding must
reject exhaustion rather than wrap. Random lease/acquisition IDs prevent identity
reuse; **they are not the monotonic fencing token**. Epoch plus incarnation binds
library operations, while lease plus ETag is the actual service-enforced fence.

### Publish and finish

Within the mutation lane, check the trusted original handle, schema, scope,
incarnation, policy and lifecycle. Allocate an immutable operation ID and freeze
the typed payloads and request digest. Durably record the reconciliation descriptor
described below before dispatching publication. Resolve prior committed references, stage
new immutable objects/pages, then propose the next revision with its receipt.
Replace the authority with original lease ID plus exact base ETag. **The service's
acceptance of that one replacement is the linearization point.** Before acceptance
readers see the previous root; after it a fresh primary reader sees the new root.
Existing readers may finish the old snapshot because its dependencies are immutable.

A same-owner ETag conflict should be prevented by the lane. If it occurs, do not
discard the condition or automatically rebase. Reconcile first; only a definitively
uncommitted operation may be explicitly replanned on a fresh base with the same
still-valid acquisition and known slot semantics. Unknown outcomes stop the lane.
Before dispatching a replanned attempt, durably append its exact base ETag/revision
and proposed revision to the operation's reconciliation descriptor. Recovery must
account for every dispatched attempt; an older attempt's rejection cannot establish
noncommit for the operation after replanning.
No retry substitutes a successor's identity. Missing/wrong ownership, policy or
format fails before logical mutation; a stale staging upload still does not commit.

Handles transition through active, uncertain, lost and closed states. Uncertain
network outcomes suspend new mutations until reconciled; definitive authoritative
loss makes the handle terminal. Local guards remain an early rejection optimization.
Cancellation closes admission to the handle, drains submitted persistence where
possible, and retains ambiguous outcomes for reconciliation. Closing or cancelling
Python work does not abort an already accepted service request. Release addresses
only the original lease, after local admission closes; failed release may delay a
successor until expiry. Never reacquire to make an old invocation finish.

## Idempotency and ambiguous outcomes

An operation identity is `(scope, incarnation, acquisition_id, operation_id)` with
a digest of immutable intent, including logical keys and typed payload descriptors.
Its receipt contains the accepted revision and method result (for example returned
checkpoint config or deletion count). Matching identity/digest confirms acceptance;
reuse with another digest is an error. Receipt lookup is through committed membership,
not the presence of a staged receipt object.

Before dispatch, the caller/adapter must have a durable reconciliation descriptor
that survives the publishing worker: scope/thread/incarnation, originating
acquisition and operation IDs, intent digest, base ETag/revision and proposed
revision. It contains no lease ID or payload. Persist it in an invocation-keyed
journal accessible to recovery, with that invocation identity known independently
before the run. The journal is diagnostic intent, not a second commit authority;
only a receipt reachable from the authority proves acceptance. Journal persistence
must complete before dispatch, and a resumed operation must find its original
descriptor rather than allocate another ID. The exact public API and bounded
journal implementation are integration gates, not shipped features.

If the descriptor is unavailable or its mapping to the intended operation is
ambiguous, return **outcome unknown even within the receipt window**. Identical
digests may describe separate mapped-slot operations; neither a matching digest
nor guessing from the latest checkpoint identifies the lost call. Journals need
explicit retention/capacity limits too; pruning one intentionally ends the ability
to reconcile that invocation unless the caller retained its descriptor elsewhere.

A timeout, disconnect, cancellation or SDK retry failure may follow acceptance.
An old-root GET may race a still-in-flight PUT, so absence alone proves nothing.
Transport retry is permitted only with identical bytes, original lease and original
base ETag; after success a replay may get a precondition failure that requires receipt
lookup. Never turn that failure into an unconditional PUT or refresh-and-replay a
mapped overwrite. After subsequent revisions, the carried-forward receipt still
proves the earlier outcome even if the visible slot changed or checkpoint was deleted.

Bound the receipt index by an explicitly configured revision window, recorded with
an oldest-covered revision in the authority. Receipt pruning itself is a fenced
commit. **Noncommit is conclusive only when the exact attempted CAS can no longer
land and the retained receipt range covers every revision where it could have
landed.** For example, takeover with a different lease or a confirmed changed ETag
can exclude the old request, but a local timeout cannot. Older/insufficient evidence
returns an explicit **outcome unknown**, never a fabricated success or safe-to-retry
signal. Bounded receipts cannot resolve arbitrarily old retries. Receipt-window
size, caller-visible reconciliation API and operator archive policy need maintainer
approval; no time-based deduplication promise is implied by a revision window.

## Failure and interleaving table

All candidate outcomes below are **required properties to test**, not new measured
results. A and B denote different acquisitions; R is the previously committed root.

| Interleaving or failure | Resulting logical and physical state | Recovery or proof obligation |
| --- | --- | --- |
| Concurrent first creation or crash before acquiring | Empty authority or no authority; no checkpoint membership | Create-only bootstrap; losing creator reads/validates, never replaces. |
| Acquire response lost | Lease may belong to A; R unchanged; no active handle returned | Abandon attempt, let finite lease clear; no guessed ownership or implicit new acquire for the same invocation. Never retry Acquire with that proposed ID. |
| Delayed duplicate Acquire(A) arrives after B took over and expired without an epoch write | Without replay prevention, A could regain its old ID while the old ETag still matches | At most one wire Acquire per ID, including SDK/transport retries. Fault-injected duplicate must demonstrate why this policy is mandatory. |
| A acquires, crashes before epoch publication | R remains; predecessor is already fenced by A's new service lease | B later acquires and increments the last persisted epoch, not a process counter. |
| Epoch update accepted, response lost | New acquisition/epoch may be persisted, membership still R | Read primary conditioned on the original lease ID and match acquisition/epoch before admitting a recovered handle; an unconditioned GET can return A's epoch after B acquires but before B updates it. Any later commit still needs valid lease plus ETag. |
| Crash/serializer failure during object/page staging | R remains; zero or more unreachable objects/blocks | Do not scan them into membership. GC only at its safe boundary. |
| Complete staging, crash before authority PUT | R remains; complete candidate is still invisible by latest/by-ID/list | Restart reads R; no automatic promotion of a found manifest. |
| Authority PUT accepted, response lost or process dies | Entire new membership and receipt accepted; no partial manifest | Recover pre-dispatch descriptor and match committed receipt; later revisions preserve it within the window. Missing descriptor means unknown, not digest-based guessing. |
| Authority PUT outcome unknown, GET still returns R | Request may still be in flight | Stop lane; absence is not rejection. Retain staging until outcome resolved or safely retired. |
| Receipt exists only as an orphan | No accepted commit proven | Read authority membership, never treat a standalone receipt blob as success. |
| Lease expires before publish | Supplied expired ID rejected while expired; R unchanged | Original renewal may succeed before modification/takeover; test this separately, never call it permanent revocation. |
| Nonzero break starts while A publishes | A may still publish during breaking if conditions hold | Break initiation is not the fence; inspect accepted state. After completed break the old ID fails. |
| B acquires after expiry/break; A resumes before local detection and before B's epoch update | A's PUT must fail even with an unchanged ETag; B inherits the last accepted root | Test independent processes and exact lease header on authority. |
| A passes local guard; B takes over before A's PUT | Staging may succeed; logical publication rejected | Service fence closes the check/upload window, unlike V1. |
| A's PUT linearizes before B acquires but returns afterward | A's commit is legitimate and inherited by B | Reconcile receipt; response order is not commit order. |
| Missing/wrong lease with active authority, or correct lease with stale ETag | Authority replacement rejected; R or successor root intact | Preserve status/error classification; missing context also fails in library even when blob is unlocked. |
| Same owner publishes two pending batches concurrently | One serialized lane preserves first-wins/mapped order; accidental same-base CAS loses | No ETag retry loop that drops the winner; explicitly replan only known noncommits. |
| Two candidates use same checkpoint ID or channel version with different content | Retained identity conflict; immutable committed bytes unchanged | Same bytes may deduplicate; differing bytes cannot overwrite. Classify change from V1. |
| `put_writes` succeeds before target checkpoint is published | Slot membership retained but no tuple yet | Later checkpoint links it; quota/retirement handles abandoned slots. |
| Mapped overwrite or deletion follows a commit whose response was lost | Old effect no longer visible, receipt still proves acceptance within its window | Reconcile before replay; outside retained evidence report unknown. |
| Large SDK upload stages blocks, retries finalization across takeover | Objects may finish; no membership unless authority CAS accepted | Unique block IDs, conditional finalization, unchanged authority headers; test both transports. |
| Cancellation/release races an in-flight commit | Commit may precede release or fail after it; no rollback promise | Close local lane, reconcile submitted operation; stale release cannot release B's lease. |
| Reader captures R; retention publishes a new root | Reader can finish R; new readers see retained membership only | No physical delete until reader/request quiescence; pinned dependencies include values and pending writes. |
| GC scan or delete fails; worker pauses mid-sweep | Some unreachable objects remain; reachable state must be untouched | Keep maintenance boundary closed until outstanding operations terminate; resume only with fresh inventory. |
| Logical thread deletion followed by delayed A or attempted recreation | Tombstone rejects writes and recreation; old handle remains invalid | Authority/epoch survive. Public thread ID reuse is unsupported in the initial protocol; fresh ownership cannot reinterpret an old config. |
| Unknown format, policy mismatch, cross-container handle or corrupt reference | Fail closed, no scan fallback or repair mutation | Operator diagnoses compatibility/integrity; do not delete markers to force downgrade. |
| B operates on a distinct thread | Separate authority and lease; independent progress | Test shared client pools and storage-scope normalization without cross-thread coupling. |

## Retention, deletion and bounded growth

Retention is a logical commit: remove checkpoint/slot membership and recompute the
namespace latest value in the same publication, preserving values referenced by
survivors. Counts report logical removals, not physical deletion. Preserve parent
IDs as lineage even when the parent is pruned; preserve every actual value dependency.
An old checkpoint below a published retirement cutoff cannot be reinserted by a
delayed retry. The existing before/keep-last operations can advance a per-namespace
monotonic retired-ID cutoff; define inclusive/exclusive encoding explicitly in
fixtures, including keep-last zero. This restricts historical-ID insertion compared
with V1 and needs maintainer acceptance. Arbitrary sparse deletion would need
tombstones or another bounded admission rule; it is not silently supported.
Apply the cutoff to pending-write targets as well as checkpoint publication, so
late `put_writes` cannot repopulate retired IDs as unattached slots.

Thread deletion publishes an empty, tombstoned incarnation and preserves receipts
within their window. Keep the authority and its increasing epoch. **Public thread
ID reuse is unsupported in the initial target protocol**, even under a fresh lease.
V1 configs have only thread, namespace and checkpoint ID; a new handle cannot tell
whether a saved selector belongs to a previous incarnation. Reads of a tombstoned
thread return no tuples; mutations/recreation fail rather than alias old selectors
to new data. Use a new public thread ID for new work. Future reuse would require
incarnation-bound checkpoint selectors, returned/parent configs and pending targets,
with explicit untagged-selector rules and compatibility evidence. Erasing the
authority requires retiring the entire storage scope with all old clients excluded,
not normal `delete_thread` behavior.

**Initial physical GC requires externally established quiescence**, not merely
owning the writer lease. Stop admission and drain or terminate every affected
reader (including lazy iterators), writer, staging upload, retry, maintenance
worker and ambiguous request; prevent paused processes from resuming. Acquire
maintenance ownership, inventory read-only, and mark from current membership,
explicitly retained roots, receipt dependencies and unresolved operations. If
reachability or quiescence is uncertain, delete nothing. Sweep only unreachable
object names from that inventory; never authority/tombstone state. Keep the boundary
closed through completion or failure recovery, including outstanding delete requests.
An abandoned sweep must not resume after normal traffic starts.

Age grace periods and a fresh reachability check alone leave a check/delete race.
Online GC is deferred: it would need durable reader-pin registration atomic with
retirement, in-flight staging protection, and safe cancellation of expired pins.
Nonexpiring pins protect arbitrarily paused readers but can leak space; expiring
pins require readers to fail/restart rather than resume an unprotected snapshot.
Neither property is supplied by a writer lease. Until proven, logical retention
may run under ownership, but physical reclamation remains offline.

Bound authority bytes and page fan-out; use a copy-on-write indexed structure rather
than copying the entire history into each root. Bound receipt revisions, retained
snapshot roots, namespace count, checkpoint membership, **all live pending slots
(attached and unattached)**, reconciliation journals, staging bytes and operation
concurrency through explicit quotas. Also cap aggregate live manifest entries and
reachable bytes, including pending objects and shared values: repeatedly adding
fresh task IDs to one checkpoint must hit a limit even if each batch is small.
Reserve bounded maintenance headroom so retention/receipt-pruning commits can free
capacity when normal admission reaches its quota. Admission must
stop with an actionable capacity error before exceeding those limits, not drop
checkpoints or weaken conditions. Old superseded pages can accumulate until a safe
sweep; online operation with no GC cannot promise bounded total bytes indefinitely.
Unlimited historical reads, infinite retry reconciliation and bounded storage are
not simultaneously promised. Thresholds, cutoff behavior and maintenance frequency
are acceptance inputs, not chosen production defaults in this document.

## API, topology and rollout

| Consumer/topology | Proposed compatibility contract |
| --- | --- |
| Existing V1 direct saver users | No behavior/default change in this work. Legacy reader/writer and fixtures stay until explicit migration/release decision. |
| New-format standalone use | Explicit acquisition context for a new invocation, carried through all mutations, including deletion methods without config parameters. No per-method auto-acquire. Public names/signatures require API review; read-only use needs no write handle. |
| Adapter-managed native sync/async and buffered/true streaming | Acquire on the saver authority, validate topology before graph execution, propagate trusted handle through callback/task/executor paths, and finish/release original acquisition. |
| Platform runs/state updates | Route graph and update-state writes through the same ownership, including saver-returned configs. A Platform run lock or thread-store transaction is not a substitute. |
| Service Bus and experimental Durable Activities | Audit every persistence path and delivery/retry identity before opting in. Durable replay/cancellation never transports an old lease as user history or implies terminated Activity execution. Reject new-format writes on unintegrated paths; no silent V1 fallback. |
| In-process/custom lock or separate marker container | Not sufficient to authorize new-format publication. Fail configuration validation unless a reviewed capability binds the exact saver authority; do not hold two unrelated leases and call it atomic. |

The proposed standalone policy is deliberately the same leased engine, not an
unfenced format. Automatic per-call leasing could serialize `put` while allowing
an obsolete graph run to obtain fresh ownership on its next call; it is rejected
for initial adoption. If measured compatibility/cost later justifies another
policy, it needs a new decision, a persisted incompatible policy boundary and the
same canonical engine. It must never write unfenced into lease-required threads.

### Migration and rollback

Deploy readers capable of explicit V1 and target decoding before enabling target
writers, but **reader-first rollout does not authorize shared old/new writes**.
Upgraded nodes can remain in unchanged V1 mode during rollout. Migrate a thread
only after all its readers, writers, background work and maintenance are quiesced.
The initial supported migration unit should be an isolated container; per-thread
routing during a rolling fleet requires equally strong exclusion and its own proof.

Use a distinct target container and credentials whose grants exclude legacy
processes from target writes and deletes. A new prefix or unknown hint version
alone cannot stop old code that ignores it; old `put_writes` and deletion paths
are especially important. Account-wide credentials defeat container isolation and
must be replaced/scoped before cutover. This is an operator prerequisite, not an
authorization change made by this document.

Preflight is read-only: inventory all source namespaces and actual commit markers,
not only latest hints. **Inventory pending-write slots independently of checkpoint
markers**, including pending-only namespaces and checkpoint IDs with no
`checkpoint.bin`; V1 `put_writes` can persist them before tuple publication.
Detect stale hints, missing/corrupt dependencies, duplicate
identity conflicts, incomplete lineage and serializer incompatibility. Stop on
ambiguous state rather than selecting a convenient checkpoint. Back up the entire
quiesced source, preserve its fixture bytes, and record source identity/ETags or
digests in a migration journal. No destructive repair is implicit in import.

Copy existing typed bytes and metadata into target objects under the canonical
protocol, preserving IDs, branches, empty values and pending-slot semantics. Publish
bounded import batches with durable receipts/journal progress; interrupted imports
are resumable only against the same frozen source. The target remains unserved
until all batches validate: compare full logical tuples, latest/by-ID/list,
metadata filters, namespaces, replay order and reachability, through sync/native
async/executor readers. Separately compare the independently inventoried pending
slots by namespace, checkpoint ID, task ID, numeric index, channel, task path,
serializer tag and typed contents, including those not yet attached to a tuple.
Import those slots as committed unattached membership without fabricating a
checkpoint; later checkpoint publication must retain their first-write-wins and
mapped-slot behavior. Tuple comparison alone cannot detect their loss. Stop cutover
if any slot is corrupt, ambiguous or cannot be preserved within target limits.
No dual writing. Perform one verified traffic cutover;
leave the source read-only until explicit retention authorization.

Before target writes begin, rollback can return a drained fleet to its unchanged
source. After target writes begin, switching back loses those commits and may
repeat external effects: reverse migration is **unsupported until separately
implemented and verified**. Restore/export requires quiescence, reconciliation and
explicit acceptance of any data loss. Never overwrite an active authority with a
backup, reset epochs, remove an unknown format to downgrade, or silently point an
old reader at target data. Legacy writer removal needs a migration window, release
classification, usage evidence and maintainer approval, not an arbitrary date here.

## Alternatives and cost decision

| Alternative | Safety/compatibility trade-off | Decision proposed here |
| --- | --- | --- |
| Current guard and recovery | No format migration or added guard I/O; pre-detection/check-upload races remain, and failures may follow commit | Retain unchanged for current V1, disclose residual risk; not strict fencing. |
| More ETags, create-only data, or lease only the latest hint | Conditions apply to individual blobs; independently readable markers and pending writes bypass authority | Reject as a layout-preserving fencing solution. |
| One leased blob containing all state | One conditioned replacement can hold ownership and complete state; avoids cross-object dependency GC | Keep as feasibility comparator for bounded small threads; whole-state rewrites, payload/history size and contention may dominate. Do not dismiss without measurements. |
| Immutable objects plus leased manifest authority | Single logical commit; immutable history and shared values; additional indexes, receipts, migration and GC | Preferred candidate subject to service proof and budgets, not declared faster/cheaper. |
| Ownership-aware transactional backend | Ownership validation and state mutation must share one partition/transaction; backend switch alone is insufficient | Alternative if Blob proof or costs fail. Table entity-group/Cosmos transactional-batch capacity, RBAC, import and cost require separate design; no new infrastructure selected. |

For the existing six-channel/three-write/history-two benchmark, the recorded V1
budget is **12 requests per put and 3 per put_writes** (specific harness, not a
universal count). Its clean write includes hint GET, marker HEAD, dirty/clean PUTs
and payload uploads. Existing timing observations in [testing](testing.md) are
dated V1 measurements, not candidate performance.

Candidate structural costs, **unmeasured**: acquisition needs lease acquisition,
authority GET and epoch PUT (plus first creation), renewal/release add requests;
each mutation stages changed data/index/receipt pages and publishes one authority
PUT, plus required reads/reconciliation and the mandatory durable pre-dispatch
journal write. Include journal persistence, recovery reads and pruning in request,
storage and latency measurements; the journal backend is still an integration
decision. Latest/by-ID add authority and indexed-page
reads; no claim that removing legacy hint scans offsets this. Physical GC adds
inventory GET/LIST and DELETE traffic; abandoned staging and retained roots cost
storage. Authority serialization makes a hot thread a throughput bottleneck even
when different threads scale independently.

Reuse the existing benchmark for a bounded, justified matrix: histories 10 through
10,000; channels 5/20/100; payloads 1 KB through 1 MB; pending writes 1/10/100;
independent-thread concurrency 1/10/100 and same-thread conflicts. Do not run a
costly full Cartesian product. Measure sync, native async and relevant executor
paths; count GET/HEAD/PUT/LIST/DELETE/lease and retries, p50/p95/p99 latency,
throughput, CPU/memory, live and orphan bytes, page/authority growth, retention and
recovery cost. Pin versions, region, hardware, sample counts and regional pricing
date. Counting fakes establish request structure, Azurite local SDK behavior, Azure
service measurements cloud latency/cost. Maintainer-approved quantitative budgets
are required before optimization or default activation; none is invented here.

## Evidence gates and staged work

No candidate protocol tests, Azurite runs, Azure operations or benchmarks were
performed for this document. Documentation validation is not protocol verification.
Keep all current regression assertions and compatibility fixtures intact, including
the mixed-fleet expected failure and the nonexistent-target lease discrepancy.

| Evidence layer | What it can establish | What it cannot establish |
| --- | --- | --- |
| Deterministic model/fake tests | Every schedule in the failure table; immutable membership/receipts, slot rules, corruption refusal, inter-API equivalence and counterexamples when lease/ETag/membership checks are removed | Whether the model matches Azure, SDK wire retries or host behavior. |
| Azurite with real sync/aio SDKs | Encodings, supported conditional requests, actual emitted headers, local multi-process barriers, block-path and migration exercises on the pinned emulator | Azure lease edge semantics, regional consistency/latency, Managed Identity, real host turnover or Flex scale-out. Preserve discrepancies as failures. |
| Separately authorized Azure storage proof | Service lease-plus-ETag behavior on the exact target, independent-process takeover before detection, expiry/renewal/breaking boundaries, rejected staging invisibility, real response/error behavior and measured requests | Functions lifecycle, production default safety, all regions/plans, or exactly-once application effects. |
| Installed candidate wheel on local Functions host | Ownership propagation through supported routes, cancellation/executor behavior and refusal of unsafe topologies on that host/backend | Azure identity, service faults or distinct cloud host instances. |
| Authorized Flex validation | Exact candidate/versions/topology under observed worker/host turnover, long runs, contention and representative graphs, migration and supported maintenance | Universal scale-out or plans/regions not exercised; configured instance counts alone prove nothing. |

The publication service proof must drive the acquisition, staging, publication,
reconciliation and reader-visibility schedules in the failure table with synthetic data and
independent processes using deterministic barriers, not sleep as correctness
evidence. Include missing/wrong lease, stale ETag, same-ID/value conflicts, pending
slot conflicts, same-owner concurrency, guard-before-upload takeover, block
finalization, lost acquire/epoch/publish/release responses and later receipts,
fresh-reader visibility and distinct threads. Maintenance and migration schedules,
including GC/read races and failed-sweep recovery, belong to their linked children
after the engine and integration exist; they do not gate the initial publication
proof. Distinguish injected
client response loss from genuine service/network failures. Retain exact source,
wheel, Python/LangGraph/SDK/REST versions, sanitized operation/status traces,
failures/skips, resource owner, spend/time limits and confirmed teardown. No live
experiment is authorized by this record.

### Existing work and dependencies

The existing children below are the work breakdown, not new implementation work
performed here. Titles describe the work; issue links are context, not numbered
acceptance references. Priorities are not changed by this record.

| Work | Prerequisite and allowable preparation | Evidence required for acceptance |
| --- | --- | --- |
| [Validate lease-fenced atomic manifest publication on Azure](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1098) | Draft invariants here; offline harness preparation can precede final ADR acceptance | Deterministic, emulator and separately authorized Azure comparison; every service boundary above; sanitized evidence and teardown; go/no-go feeds maintainer decision. |
| [Implement a unified versioned checkpoint commit engine](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1099) | Accepted ADR and successful service proof; agree ownership interface first | Frozen layout/schema/limits, immutable objects, conditioned root commit, bounded receipts/indexes, fault/mutation tests and real-writer fixtures; no default switch. |
| [Bind checkpoint publication to acquisition-scoped ownership](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1100) | Accepted ADR and service proof; can develop alongside engine after interface agreement | Original-identity propagation, terminal-loss lifecycle, expiry/break/cancellation tests, topology refusal, executor isolation and sanitized errors. |
| [Integrate unified commits with the LangGraph checkpoint contract](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1101) | Engine and ownership accepted; contract-test preparation can start earlier | Full saver contract audit, cross-API reads/writes, pending-slot semantics and representative upstream graphs on supported surfaces; preserve V1 fixtures and ≥95% coverage. |
| [Implement safe retention and garbage collection for manifest-backed checkpoints](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1102) | Agreed engine/ownership contract; final acceptance after integration | Logical tombstones/cutoffs, quiescent mark/sweep proof, paused reader/staging/ambiguous-request protection, partial sweep recovery, dry-run and costs. Online GC deferred unless separately proven. |
| [Support migration from legacy checkpoints to the unified format](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1103) | Agreed format and ownership; final validation after integration, coordinated with maintenance | Published fixtures unchanged, frozen-source inventory and import, interrupted-copy recovery, isolated destination, tuple/lineage/replay comparison and explicit rollback boundary. |
| [Benchmark and optimize unified checkpoint persistence](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1104) | V1 baseline can start with existing I/O work; candidate comparison after engine/integration and relevant migration/maintenance | Pinned workload, request/latency/storage/GC comparison and agreed budgets; no emulator-to-cloud extrapolation or speculative unfenced policy. |
| [Validate unified checkpoint persistence on real Azure Functions](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1105) | Accepted ADR and relevant children accepted or explicitly deferred with evidence/scope; harness preparation may precede final certification | Authorized pinned-wheel Flex deployment, observed process/host identities, long-run and takeover schedules, migration/GC/topology proof, cleanup, updated reference/runbook and explicit release decision. |

The reviewed ADR and service proof gate implementation; the parent need not close
first. If service proof rejects the candidate, revise this record and the affected
children before proceeding. After integration, maintenance, migration and candidate
benchmark work can proceed in parallel where interfaces allow. Coordinate existing
[Blob I/O work](https://github.com/yeongseon/azure-functions-langgraph-python/issues/860),
[topology validation](https://github.com/yeongseon/azure-functions-langgraph-python/issues/880),
[production reference](https://github.com/yeongseon/azure-functions-langgraph-python/issues/882)
and [Durable lifecycle evidence](https://github.com/yeongseon/azure-functions-langgraph-python/issues/811).
Do not take over or rewrite the separate
[contributor hint work](https://github.com/yeongseon/azure-functions-langgraph-python/issues/990).

## Operational follow-up, non-goals and maintainer decisions

Until a candidate is accepted and verified, use the existing
[lease safety/recovery guidance](production-guide.md#blob-lease-safety-and-recovery)
and [guard contract](production-guide.md#opt-in-guard-for-blob-checkpoint-writes-790)
with their residual risks. A lease break is not proof an old process stopped;
quiesce retries and maintenance, inspect lineage/values/pending writes, and
reconcile external effects before admitting a successor. The
[legacy stale-hint recovery](blob-checkpoint-format.md#offline-recovery-of-a-stale-clean-hint)
is not verified recovery for failed concurrent post-commit invalidation.

The production-validation child owns updates to the reference, guide/runbook,
architecture/sequence diagrams and observability guidance **after evidence exists**.
Record lost-ownership, publication conflict, outcome unknown, incompatible format
and integrity failures separately; keep lease IDs and payloads out of telemetry.
Preserve historical guard-off Flex results rather than relabeling them fenced.
This proposal alone does not justify changing those pages' support claims.

Explicit non-goals: runtime implementation; default activation; in-place or
automatic destructive conversion; a permanent second saver/format; arbitrary
privileged-writer isolation; transparent legacy/new mixed writers; online physical
GC; deleted public thread ID reuse; automatic replay; exactly-once external effects; account-wide atomic listing;
multi-region failover; new infrastructure; changing versions, releases or CI gates;
and replacing the contributor's existing hint contract.

**Decision requested, not recorded as granted:**

- Accept or revise the leased immutable-manifest candidate and its exact
  supersession boundary, including allowed writes while breaking and original-lease
  renewal before takeover. No production strict-fencing support until service proof.
- Accept or revise explicit invocation ownership for direct callers, no initial
  unfenced/per-call policy, same-ID conflict behavior, atomic pending batches,
  retirement cutoffs, durable tombstones and no initial deleted-thread ID reuse.
  Classify public/persisted compatibility.
- Choose reviewed schema/size/retention/receipt/capacity budgets and a reconciliation
  interface with durable pre-dispatch descriptors, and explicit unknown outcomes
  beyond retained evidence or without a recoverable descriptor. Accept offline
  GC and the operational requirement to exclude resumable old processes.
- Approve isolated-container migration requirements, legacy support/deprecation
  window and rollback boundary; decide which adapters/topologies can opt in first.
- Separately authorize service experiments, then record measured feasibility and
  cost acceptance. Any later default, support or release change needs its own
  explicit maintainer decision and applicable review gates.

The maintainer's decision entry must link the issue comment, name the reviewed
document/source revision, record accepted/rejected choices, unresolved evidence
and child deferrals. No such acceptance is available for this proposed protocol.
The pre-write Codex consultation informed the breaking/renewal boundary, carried
receipts, quiescent GC and isolated migration. Adversarial AI review is advisory,
not maintainer approval, executed tests or Azure certification.
