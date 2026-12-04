## v0.13.0 (2026-11-06)

### Notes

> **Upgrading from 0.12.x?** This release has three breaking changes. Read the [upgrade notes](#upgrade-notes-added-after-release) below before upgrading.

### ⚠️ Breaking Changes

- **streaming:** enforce native client configuration admission policy (#770, `7bf241c`)
- **platform:** require shared thread stores with scale-out guards (#742, `8ed54bd`)
- **native:** restrict client configuration before run admission (#740, `72e5315`)

#### Upgrade notes (added after release)

0.13.0 contains three breaking changes.

Each one fails loudly (an HTTP 400 or a startup `RuntimeError`) instead of changing behavior silently. Code samples, the full list of behavior changes and the opt-in additions are in [Adapter Reference, Upgrading](https://github.com/yeongseon/azure-functions-langgraph-python/blob/v0.13.0/docs/adapter-reference.md#upgrading).

**Breaking**

- **Classic native configuration (#740).** `LangGraphApp` native invoke and stream routes accept only `config.configurable`, and only `thread_id` by default. Anything else returns a sanitized HTTP 400 before authorization, locking or graph execution. Bind trusted defaults with `graph.with_config(...)`, and allow application fields explicitly with `app.register(graph, "agent", allowed_configurable_keys=frozenset({"locale"}))`.
- **True-stream configuration (#770).** `StreamingLangGraphApp` invoke and stream apply the same admission policy, with the same migration.
- **Platform needs a shared thread store (#742).** With `platform_compat=True`, setting `AZFUNC_LANGGRAPH_LOCK_BACKEND` to anything other than `inprocess` now also makes `app.function_app` raise `RuntimeError` while the thread store is still the default `InMemoryThreadStore`. Assign a shared store such as `AzureTableThreadStore` to `app.thread_store` before accessing `app.function_app`, or unset both guard variables for local development.

**Behavior changes to check:** native `RUN` authorization is now enforced (#722); non-dictionary buffered-stream events are plain JSON, so JSON-decode each `data:` frame (#731); Azure Table can store chunked JSON, so upgrade every reader before any writer (#728); `COSMOS_DISABLE_SSL` is honored only for loopback endpoints (#721).

**A limit that is unchanged:** Blob marker leases do not fence checkpoint writes after lease loss. The evidence and the decision are in [DESIGN.md, section 15](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/DESIGN.md#15-blob-stale-writer-decision-record-765).

### Features

- **service-bus:** add explicit session-aware thread routing (#754, `079fd07`)
- **service-bus:** guard opt-in session-exclusive topology (#757, `c73ab52`)
- **streaming:** add an authorization hook to true-stream routes (#782, `b9eb29e`)

### Bug Fixes

- **auth:** enforce RUN authorization on native invoke and stream routes (#722, `176b67b`)
- **blob:** preserve pending-write replay order by task path (#741, `e970581`)
- **checkpoint:** recover committed state after hint publication failure (#771, `fad1d23`)
- **cosmos:** close displaced emulator clients (#755, `4eff495`)
- **cosmos:** honor COSMOS_DISABLE_SSL only for loopback endpoints (#721, `dae81a0`)
- **durable:** honor automatic async-only graph detection , closes [#653](https://github.com/yeongseon/azure-functions-langgraph-python/issues/653) (#676, `041cd2c`)
- **durable:** propagate host cancellation after observer cleanup (#751, `c1c04c3`)
- **durable:** serialize graph results before returning activity output (#727, `e460be9`)
- **locks:** keep owner bookkeeping atomic when handing off an in-process lock , closes [#641](https://github.com/yeongseon/azure-functions-langgraph-python/issues/641) (#663, `4c42e4f`)
- **locks:** make duplicate in-process releases atomic with token validation (#724, `7e293f9`)
- **locks:** release leases acquired concurrently with close , closes [#642](https://github.com/yeongseon/azure-functions-langgraph-python/issues/642) (#665, `062cb41`)
- **native:** preserve structured non-dict stream events in SSE JSON (#731, `042a98d`)
- **native:** sanitize decoder recursion before run admission (#748, `0e1543c`)
- **native:** sanitize immediate async stream construction failures (#753, `2f87d22`)
- **native:** serialize invoke outputs before reporting completion (#730, `c49068d`)
- **observability:** track overlapping spans independently of caller request IDs , closes [#654](https://github.com/yeongseon/azure-functions-langgraph-python/issues/654) (#677, `e92df35`)
- **openapi:** convert immutable route parameters at the companion-package boundary , closes [#655](https://github.com/yeongseon/azure-functions-langgraph-python/issues/655) (#678, `6969c18`)
- **platform:** bound run-lock renewal worker shutdown (#773, `f717e21`)
- **platform:** honor supported RunCreate context and metadata fields , closes [#649](https://github.com/yeongseon/azure-functions-langgraph-python/issues/649) (#672, `2335299`)
- **platform:** propagate state-update run-lock release failures (#769, `f32c822`)
- **platform:** release both locks when pre-execution setup fails (#723, `18048e6`)
  Historical reference correction: the original notes also linked `3f70c48` here, but that commit belongs to security testing and auditing (#707), not the lock-release fix.
- **platform:** serialize state updates with active graph runs , closes [#657](https://github.com/yeongseon/azure-functions-langgraph-python/issues/657) (#680, `9b7b0fe`)
- **platform:** surface Azure Table run-lock renewal worker failures (#729, `32597ed`)
- **platform:** validate configurable before acquiring run locks , closes [#648](https://github.com/yeongseon/azure-functions-langgraph-python/issues/648) (#671, `c046c3f`)
- **postgres:** forward None to disable prepared statements , closes [#643](https://github.com/yeongseon/azure-functions-langgraph-python/issues/643) (#666, `03fcc8d`)
- **runtime:** retain thread ownership until cancelled synchronous invokes finish (#675, `5acb9fe`)
- **service-bus:** annotate the trigger handlers with the real message type (#798, `17eec0c`)
- **service-bus:** bound lock-contention waiting before broker redelivery (#726, `e4f6ee3`)
- **stores:** respect Azure Table property limits and retain release failures (#728, `9060ec3`)
- **stores:** retain in-memory run ownership during renewal and updates (#662, `51c4cba`)
- **stores:** retry owner-fenced Azure Table run-lock release CAS (#725, `1820d1a`)
- **stream:** finish buffered async iterator cleanup before releasing the thread lock , closes [#650](https://github.com/yeongseon/azure-functions-langgraph-python/issues/650) (#673, `b9019cd`)
- **streaming:** bind resource ownership to transport execution (#756, `dbfd67c`)
- **streaming:** close observer spans on terminal-yield and invoke cancellation (#732, `ef72421`)
- **streaming:** release thread locks when iterator cleanup fails , closes [#656](https://github.com/yeongseon/azure-functions-langgraph-python/issues/656) (#679, `6a779c1`)
- **streaming:** retain tokens acquired after request cancellation (#674, `24e9f7e`)

**Full Changelog**: https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.12.2...v0.13.0

<!-- release-notes-format: v1 -->
