# Changelog

All notable changes to this project will be documented in this file.
## [0.18.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.17.2...v0.18.0) (2026-12-24)


### Features

* **tools:** let the blob fencing probe authenticate with Microsoft Entra ID ([#1248](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1248)) ([c87bf55](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c87bf559313dbca60407cebb846b3abf96849841))


### Bug Fixes

* **imports:** keep star import working without the otel extra ([#1288](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1288)) ([8a86f6f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/8a86f6f2e6e925626195bb94f9a70436c6fb1032)), closes [#1287](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1287)

## [0.17.2](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.17.1...v0.17.2) (2026-12-21)


### Bug Fixes

* **deps:** bump the python-dependencies group across 1 directory with 2 updates ([#1251](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1251)) ([a8107de](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a8107dede55f3d95592d5aa2b92d1755c76600a2))
* **streaming:** preserve stream errors, enforce request limits, and synchronize renewal cleanup ([#1282](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1282)) ([a45c3c2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a45c3c295f8ca3413dc2425ada2843f12fce3a22))

## [0.17.1](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.17.0...v0.17.1) (2026-12-17)


### Bug Fixes

* **native:** return 422 for invalid message role or content in invoke input ([#1258](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1258)) ([bb696e4](https://github.com/yeongseon/azure-functions-langgraph-python/commit/bb696e46ed5fa29c026147b9d3fa200547f0356a))

## [0.17.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.16.0...v0.17.0) (2026-12-07)


### ⚠ BREAKING CHANGES

* **security:** `LangGraphApp(async_runs="durable", authorize=...)` now raises `ValueError` at build time; the Durable routes could not enforce per-run ownership and previously ran without calling `authorize` ([#1229](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1229)). Keep `authorize` and run Durable runs in a separate app behind an ownership-enforcing ingress, or use an app-owned `DFApp`; see [Upgrading to 0.17](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/docs/security.md#upgrading-to-017-authorization-changes).
* **security:** an `authorize` callback must return exactly `True` to allow a request; other values, including truthy ones, are now denied with 403 on every route, and callback exceptions return a sanitized 500 ([#1225](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1225)).
* **security:** Platform assistant get, search and count now call `authorize` with `RUN` and the graph name, and list only allowed graphs ([#1229](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1229)).
* **native:** support JSON inputs and interrupt resume on stream routes ([#1176](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1176))
* **native:** preserve multiple stream modes and subgraph events ([#1174](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1174))
* **native:** forward server-owned runtime context to invoke and stream ([#1170](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1170))

### Features

* **native:** forward server-owned runtime context to invoke and stream ([#1170](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1170)) ([13fc77e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/13fc77e4d74712ab251d986fbb5b36e6840758eb))
* **native:** preserve multiple stream modes and subgraph events ([#1174](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1174)) ([f72c5de](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f72c5de22323b612df6c04669133190792aa4c39))
* **native:** support JSON inputs and interrupt resume on stream routes ([#1176](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1176)) ([c84fd9c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c84fd9c384e6c38ac614f3e72dfc2e18c1b60845))


### Bug Fixes

* **app:** reject a bare string for allowed_configurable_keys at registration ([#1202](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1202)) ([cc35c16](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cc35c1696c56230d2a664850556cee4d29bf2bbe))
* **checkpointers:** encode dot-only ids in Blob checkpoint paths ([#1213](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1213)) ([9ffe9a1](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9ffe9a1d5478d008d09c8a1200d14925ae7f4175))
* **checkpointers:** list all namespaces when AzureBlobCheckpointSaver.list gets no checkpoint_ns ([#1201](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1201)) ([70b7b1c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/70b7b1c97b0c835066359537f5545ea47e7418f8))
* **handlers:** redact resume answers on invoke failures and finish observer on cancelled lock release ([#1218](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1218)) ([3c68c12](https://github.com/yeongseon/azure-functions-langgraph-python/commit/3c68c12d9d274070309c78230f94c672e71e715d))
* **locks:** wait for a same-instance holder in AzureBlobLeaseThreadLock.acquire timeout ([#1200](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1200)) ([f83bec6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f83bec642c4d77748cf97b2f84108ba03aaa2a39))
* **native:** preserve structured interrupt prompts across HTTP adapters ([#1155](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1155)) ([46a1186](https://github.com/yeongseon/azure-functions-langgraph-python/commit/46a1186a0de4296271160efef63ec932a016f2f1))
* **native:** reject unsupported v2 on legacy LangGraph methods ([#1173](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1173)) ([365bc2f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/365bc2f53fe6868df8d4f2dead3af442f1d11c34))
* **native:** reject unsupported versions for bound upstream graphs on invoke ([#1219](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1219)) ([405c022](https://github.com/yeongseon/azure-functions-langgraph-python/commit/405c0224021efdb8d9eb1370f83d4ee7c57f6d1f))
* **native:** report cancelled async runs to the observer as failed ([#1189](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1189)) ([47f1a4e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/47f1a4e729ab4fd37435ade94a8708bbc9f12499))
* **native:** stop invoke resume before execution when thread lock ownership is already lost ([#1190](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1190)) ([a84e2c2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a84e2c2ab533cdd9d27e526e5d13cf73e8168017))
* **security:** allow only an explicit True from authorization callbacks and contain callback errors ([#1225](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1225)) ([e5031c3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e5031c30876c6cbeaf47d2fa802561cb9941debf))
* **security:** apply configured authorization to Platform assistant routes and refuse Durable routes with authorize ([#1229](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1229)) ([0e8010d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0e8010dd35e4274eab405a1f319d6e74b4c429ce)), closes [#1227](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1227)
* **streaming:** finish custom iterator cleanup before releasing the lock after GeneratorExit ([#1217](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1217)) ([496868e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/496868e0f82837db8e351ada377e553d10f50422))
* **streaming:** reject non-finite numbers in true-streaming invoke output ([#1180](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1180)) ([eb29870](https://github.com/yeongseon/azure-functions-langgraph-python/commit/eb298705e59228be24ca7536c35ee0f4f6072ce5))
* **streaming:** return the standard 500 when the thread lock backend raises on acquire ([#1188](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1188)) ([1d09ac0](https://github.com/yeongseon/azure-functions-langgraph-python/commit/1d09ac0276b2ec571ccf0e489c5569ef3c17ab25))
* **validation:** reject trailing newline in thread IDs and graph names ([#1182](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1182)) ([df3ef0b](https://github.com/yeongseon/azure-functions-langgraph-python/commit/df3ef0b959c1b51046b10a972528437cd110633a))

## [0.16.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.15.0...v0.16.0) (2026-12-04)


### ⚠ BREAKING CHANGES

* **native:** resume interrupted graphs with structured invoke responses ([#1133](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1133))

### Bug Fixes

* **native:** opt Functional API graphs into JSON invoke and scalar state ([#1134](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1134)) ([8bed501](https://github.com/yeongseon/azure-functions-langgraph-python/commit/8bed501bbef98c2ac6f8626e3e7ec59b0ddc24ed))
* **native:** resume interrupted graphs with structured invoke responses ([#1133](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1133)) ([3d8e95f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/3d8e95f6a805fa26957486e77ba629a9a83d6a71))

## [0.15.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.14.2...v0.15.0) (2026-12-01)


### Features

* **app:** register LangGraph routes in an existing Azure Functions app ([#998](https://github.com/yeongseon/azure-functions-langgraph-python/issues/998)) ([c678e5e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c678e5e44f18354d9bc3789fde1415c0f840e855))


### Bug Fixes

* **blob:** detect overlapping checkpoint hint publication ([#1037](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1037)) ([699109f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/699109fd36f95e12944d7784b444bf9d7a5c2016))
* **blob:** document recovery from stale checkpoint hints left by older versions ([#1024](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1024)) ([53b5868](https://github.com/yeongseon/azure-functions-langgraph-python/commit/53b58688d4306e4713e46ac07d3fcbb7f14e1237))
* **blob:** prevent concurrent commits from regressing the latest checkpoint hint ([#1106](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1106)) ([135cab8](https://github.com/yeongseon/azure-functions-langgraph-python/commit/135cab8ede23b45a03cba9575dbbd5e2682861cd))
* **deploy:** prevent Flex reference cleanup from deleting an existing resource group ([#1011](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1011)) ([af07638](https://github.com/yeongseon/azure-functions-langgraph-python/commit/af076385a6bfe18c558c60ebbaf6fa65f477357d))
* **docs:** synchronize both machine-readable LangGraph package versions with releases ([#1032](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1032)) ([6caf2ed](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6caf2ed046d5b73e53a99ac78a8c286e4340c18c))
* **durable:** normalize backend failures when creating or polling runs ([#1010](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1010)) ([cbf28a4](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cbf28a402b9d5b684aeaaf4b6c5733479994cc5f))
* **durable:** report lock backend failures before marking runs complete ([#1022](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1022)) ([480aaa7](https://github.com/yeongseon/azure-functions-langgraph-python/commit/480aaa7859035549b9577b9e7f0d50ceeb151086))
* **durable:** sanitize all failed run status responses ([#1001](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1001)) ([6c1f6a4](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6c1f6a4ebf14599440fa9f1d7bda71442fd89aaf))
* **durable:** validate run request fields before scheduling ([#1023](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1023)) ([539d839](https://github.com/yeongseon/azure-functions-langgraph-python/commit/539d839d0b624a8b217c225fc19153ca5f9e99a2))
* **examples:** improve first-run startup errors and troubleshooting ([#1107](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1107)) ([d3c4e0f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/d3c4e0f9b8ffb4c09840243ec1f38ac1c2333799))
* **openapi:** show the correct installation command when OpenAPI is missing ([#1027](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1027)) ([6cc89db](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6cc89dbe104bf37442cd860b5d0d3d19235e523e))
* **security:** follow the moved B311 suppression in the bandit policy ([#1072](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1072)) ([a6cb47c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a6cb47cbd7b41497bef810bddf605b6425870947))

## [0.14.2](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.14.1...v0.14.2) (2026-11-24)


### Bug Fixes

* **platform:** treat an empty assistant metadata filter as no filter ([#948](https://github.com/yeongseon/azure-functions-langgraph-python/issues/948)) ([f0dabeb](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f0dabeb50d4f784341a393bbeba2096a0c838f3e)), closes [#944](https://github.com/yeongseon/azure-functions-langgraph-python/issues/944)

## [0.14.1](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.14.0...v0.14.1) (2026-11-22)


### Bug Fixes

* **handlers:** report a raising thread lock release as a failed run ([#947](https://github.com/yeongseon/azure-functions-langgraph-python/issues/947)) ([e45311c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e45311c9e4775a390249947095d36a5c67300f88)), closes [#943](https://github.com/yeongseon/azure-functions-langgraph-python/issues/943)
* **handlers:** report a raising thread lock release as a failed run for async graphs ([#959](https://github.com/yeongseon/azure-functions-langgraph-python/issues/959)) ([88093f9](https://github.com/yeongseon/azure-functions-langgraph-python/commit/88093f95f0521700111ca7ebe98f6a50268d267a)), closes [#958](https://github.com/yeongseon/azure-functions-langgraph-python/issues/958)
* **handlers:** return the standard 500 when the thread lock backend raises ([#932](https://github.com/yeongseon/azure-functions-langgraph-python/issues/932)) ([b72f9dd](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b72f9dd8c31152b706767d89fb79914cead25564)), closes [#928](https://github.com/yeongseon/azure-functions-langgraph-python/issues/928)
* **locks:** keep a cancellation when the lock release raises in release_thread_lock ([#961](https://github.com/yeongseon/azure-functions-langgraph-python/issues/961)) ([9f63b00](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9f63b002b16b84cd52a64a1bba0f3976562dd2db)), closes [#960](https://github.com/yeongseon/azure-functions-langgraph-python/issues/960)
* **store:** raise KeyError when AzureTableThreadStore deletes a missing thread ([#935](https://github.com/yeongseon/azure-functions-langgraph-python/issues/935)) ([8d3dcbc](https://github.com/yeongseon/azure-functions-langgraph-python/commit/8d3dcbc89ea710b4e0e2ca958c386cd9782693b8)), closes [#934](https://github.com/yeongseon/azure-functions-langgraph-python/issues/934)

## [0.14.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.13.0...v0.14.0) (2026-11-15)


### ⚠ BREAKING CHANGES

* **durable:** the cancel endpoint no longer answers 202 {"status": "cancelled"}. A client that treated that body as final must poll GET /api/runs/{run_id} until the status is terminal (cancelled, but also success or error if the run finished first), and a client that accepted only 202 must also accept 200, which a cancel of an already finished run now answers.

### Features

* **config:** validate hosting topology and shared-state safety at app build time ([#895](https://github.com/yeongseon/azure-functions-langgraph-python/issues/895)) ([bf0bf73](https://github.com/yeongseon/azure-functions-langgraph-python/commit/bf0bf73208269f4b4cb08b7313fa38a8ae1aea26))
* **locks:** add an opt-in guard that rejects Blob checkpoint writes after detected lease loss ([#803](https://github.com/yeongseon/azure-functions-langgraph-python/issues/803)) ([51b2721](https://github.com/yeongseon/azure-functions-langgraph-python/commit/51b272110e428eb453944a3b16b1f96c8ba8f8be)), closes [#790](https://github.com/yeongseon/azure-functions-langgraph-python/issues/790)


### Bug Fixes

* **blob:** refuse to overwrite a latest hint of an unknown future version ([#902](https://github.com/yeongseon/azure-functions-langgraph-python/issues/902)) ([5ab6068](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5ab6068e4ab3fa0c9e7518273d6d47406990f80a))
* **durable:** distinguish cancellation requests from confirmed orchestration termination ([#837](https://github.com/yeongseon/azure-functions-langgraph-python/issues/837)) ([2a320af](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2a320afcdd8cf4c1e44dc4f634a9d6c7fbdcd044))
* **durable:** store sanitized error in Activity result instead of raw exception text ([#901](https://github.com/yeongseon/azure-functions-langgraph-python/issues/901)) ([d480a27](https://github.com/yeongseon/azure-functions-langgraph-python/commit/d480a275530993570371acab8eabc22269f0f6eb))
* **locking:** scope thread locks by checkpoint storage identity ([#867](https://github.com/yeongseon/azure-functions-langgraph-python/issues/867)) ([5eeb81e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5eeb81e85d7711b8f29a535603f68e279246158b))
* **platform:** align message serialization with SDK wire shapes ([#866](https://github.com/yeongseon/azure-functions-langgraph-python/issues/866)) ([5192d06](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5192d0622003565b5ba2886a64b17773bf91a032))
* **platform:** fail a state update whose run-lock release was not applied ([#846](https://github.com/yeongseon/azure-functions-langgraph-python/issues/846)) ([51ece27](https://github.com/yeongseon/azure-functions-langgraph-python/commit/51ece27c08451f9f010aa3e6b8a33a3dd13e8d5d)), closes [#836](https://github.com/yeongseon/azure-functions-langgraph-python/issues/836)
* **platform:** keep the terminal status a run left when a state update's first read is stale ([#864](https://github.com/yeongseon/azure-functions-langgraph-python/issues/864)) ([cacee4a](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cacee4af5979104b5967c2210b759e1d7b717ca1))
* **platform:** preserve concurrent metadata changes to the same thread ([#838](https://github.com/yeongseon/azure-functions-langgraph-python/issues/838)) ([017aad3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/017aad38908d166be8a48d3da0e76f2fcd46c052)), closes [#806](https://github.com/yeongseon/azure-functions-langgraph-python/issues/806)
* **platform:** refuse a state update whose prior-status read saw busy ([#850](https://github.com/yeongseon/azure-functions-langgraph-python/issues/850)) ([a4cae17](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a4cae173f327461bb64270bdaaf6aa6881839f84)), closes [#845](https://github.com/yeongseon/azure-functions-langgraph-python/issues/845)
* **platform:** release thread ownership when state-update store acquisition raises ([#814](https://github.com/yeongseon/azure-functions-langgraph-python/issues/814)) ([b6a09ca](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b6a09cac63f654c707673d423ff09f6994c77a2b)), closes [#807](https://github.com/yeongseon/azure-functions-langgraph-python/issues/807)
* **platform:** remove dangling Content-Location headers from run responses ([#870](https://github.com/yeongseon/azure-functions-langgraph-python/issues/870)) ([28bdd30](https://github.com/yeongseon/azure-functions-langgraph-python/commit/28bdd30ab3bcbb4afdcdb0f08dfc52578fc978e0))
* **platform:** verify run-lock ownership before reporting successful completion ([#815](https://github.com/yeongseon/azure-functions-langgraph-python/issues/815)) ([1958a20](https://github.com/yeongseon/azure-functions-langgraph-python/commit/1958a207d0c623aa3d1b4f67e7333c37adc776e6)), closes [#804](https://github.com/yeongseon/azure-functions-langgraph-python/issues/804)
* **runs:** remove returns from finally while preserving release errors ([#865](https://github.com/yeongseon/azure-functions-langgraph-python/issues/865)) ([12d27e7](https://github.com/yeongseon/azure-functions-langgraph-python/commit/12d27e799cdf8c9e8a55f443f2f0c9d3bb4af2e1))
* **security:** prevent per-graph auth bypass through Platform and Durable routes ([#868](https://github.com/yeongseon/azure-functions-langgraph-python/issues/868)) ([9858dbb](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9858dbbf74b8241d948e547097ba3976e58a4da2))
* **state:** support async-only checkpointers and consistent validation ([#869](https://github.com/yeongseon/azure-functions-langgraph-python/issues/869)) ([ce49690](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ce496900c64b40e063aed2514d229a8d33d724c6))
* **stores:** distinguish Azure Table renewal ETag conflicts from lost lock ownership ([#830](https://github.com/yeongseon/azure-functions-langgraph-python/issues/830)) ([4513311](https://github.com/yeongseon/azure-functions-langgraph-python/commit/45133113c6142e92834250e1bdf2332e6172748a)), closes [#805](https://github.com/yeongseon/azure-functions-langgraph-python/issues/805)
* **stores:** revoke the old owner token when reclaiming a stale Azure Table lock ([#813](https://github.com/yeongseon/azure-functions-langgraph-python/issues/813)) ([836de8e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/836de8e5499b1a62db7a70ae0ff9db4c089c1003)), closes [#808](https://github.com/yeongseon/azure-functions-langgraph-python/issues/808)


### Performance

* **blob:** parallelize checkpoint reads and stop list before over-building ([#874](https://github.com/yeongseon/azure-functions-langgraph-python/issues/874)) ([a733fa2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a733fa2f4e842d4e3d682d8de71b09bfe08462e9))
* **blob:** read blob body and metadata in one request and create write-once pending writes conditionally ([#905](https://github.com/yeongseon/azure-functions-langgraph-python/issues/905)) ([cbab801](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cbab801f2517d6edba9eb5f1f95c9fcd7b57f95f))
* **store:** add an opt-in time-ordered status index for Azure Table search ([#910](https://github.com/yeongseon/azure-functions-langgraph-python/issues/910)) ([9eb4c48](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9eb4c48c2e9476b73436ae9e521fd0a6125f75ee))

## [0.13.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.12.2...v0.13.0) (2026-11-06)


### ⚠ BREAKING CHANGES

* **streaming:** enforce native client configuration admission policy ([#770](https://github.com/yeongseon/azure-functions-langgraph-python/issues/770))
* **platform:** require shared thread stores with scale-out guards ([#742](https://github.com/yeongseon/azure-functions-langgraph-python/issues/742))
* **native:** restrict client configuration before run admission ([#740](https://github.com/yeongseon/azure-functions-langgraph-python/issues/740))

### Features

* **service-bus:** add explicit session-aware thread routing ([#754](https://github.com/yeongseon/azure-functions-langgraph-python/issues/754)) ([079fd07](https://github.com/yeongseon/azure-functions-langgraph-python/commit/079fd07a7d20658a3dae39246d95c4af1b9e443c))
* **service-bus:** guard opt-in session-exclusive topology ([#757](https://github.com/yeongseon/azure-functions-langgraph-python/issues/757)) ([c73ab52](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c73ab5200fa4580b515bfaa98e8be6ad57e0aaa4))
* **streaming:** add an authorization hook to true-stream routes ([#782](https://github.com/yeongseon/azure-functions-langgraph-python/issues/782)) ([b9eb29e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b9eb29e1e2bad22a5eb0e8aeec10d9db482e10d4))


### Bug Fixes

* **auth:** enforce RUN authorization on native invoke and stream routes ([#722](https://github.com/yeongseon/azure-functions-langgraph-python/issues/722)) ([176b67b](https://github.com/yeongseon/azure-functions-langgraph-python/commit/176b67b98ac20a4dd80d307f76271ae0f608fbe3))
* **blob:** preserve pending-write replay order by task path ([#741](https://github.com/yeongseon/azure-functions-langgraph-python/issues/741)) ([e970581](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e9705819a00ab3463a8dc578997b79019255441b))
* **checkpoint:** recover committed state after hint publication failure ([#771](https://github.com/yeongseon/azure-functions-langgraph-python/issues/771)) ([fad1d23](https://github.com/yeongseon/azure-functions-langgraph-python/commit/fad1d23b403b2d6fc87b6adf7bdbdec65b4ec5ea))
* **cosmos:** close displaced emulator client before replacement ([4eff495](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4eff4958e7a42c6f8351a0b7c69a046c327b1630))
* **cosmos:** close displaced emulator clients ([#755](https://github.com/yeongseon/azure-functions-langgraph-python/issues/755)) ([4eff495](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4eff4958e7a42c6f8351a0b7c69a046c327b1630))
* **cosmos:** honor COSMOS_DISABLE_SSL only for loopback endpoints ([#721](https://github.com/yeongseon/azure-functions-langgraph-python/issues/721)) ([dae81a0](https://github.com/yeongseon/azure-functions-langgraph-python/commit/dae81a0239b5b582536ba47afd99bcae7e132a33))
* **durable:** honor automatic async-only graph detection ([#676](https://github.com/yeongseon/azure-functions-langgraph-python/issues/676)) ([041cd2c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/041cd2cd80fa58422e5d3313dcb944e610c77152)), closes [#653](https://github.com/yeongseon/azure-functions-langgraph-python/issues/653)
* **durable:** propagate host cancellation after cleanup ([#751](https://github.com/yeongseon/azure-functions-langgraph-python/issues/751)) ([c1c04c3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c1c04c3e884ab429aa9e05733762245afb29394c))
* **durable:** propagate host cancellation after observer cleanup ([c1c04c3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c1c04c3e884ab429aa9e05733762245afb29394c))
* **durable:** serialize graph results before returning activity output ([#727](https://github.com/yeongseon/azure-functions-langgraph-python/issues/727)) ([e460be9](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e460be936af4fdefd498f99e22535b2a6dc05b29))
* **locks:** keep owner bookkeeping atomic when handing off an in-process lock ([#663](https://github.com/yeongseon/azure-functions-langgraph-python/issues/663)) ([4c42e4f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4c42e4fed2b17179c3c207d11623a37ce4188ccb)), closes [#641](https://github.com/yeongseon/azure-functions-langgraph-python/issues/641)
* **locks:** make duplicate in-process releases atomic with token validation ([#724](https://github.com/yeongseon/azure-functions-langgraph-python/issues/724)) ([7e293f9](https://github.com/yeongseon/azure-functions-langgraph-python/commit/7e293f966d073bfa81b63c93e93410324e40be06))
* **locks:** release leases acquired concurrently with close ([#665](https://github.com/yeongseon/azure-functions-langgraph-python/issues/665)) ([062cb41](https://github.com/yeongseon/azure-functions-langgraph-python/commit/062cb41ae95caf59cf2884ea81120ed8e5db2901)), closes [#642](https://github.com/yeongseon/azure-functions-langgraph-python/issues/642)
* **native:** include async stream construction in failure boundary ([2f87d22](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2f87d22a737f99984a2f4bbb07ba9beefcab7e32))
* **native:** preserve structured non-dict stream events in SSE JSON ([#731](https://github.com/yeongseon/azure-functions-langgraph-python/issues/731)) ([042a98d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/042a98d54e0454df72da8ac5f91ee4b001d0df9d))
* **native:** restrict client configuration before run admission ([#740](https://github.com/yeongseon/azure-functions-langgraph-python/issues/740)) ([72e5315](https://github.com/yeongseon/azure-functions-langgraph-python/commit/72e53158eea27cf778e1220d8047567e2738d9eb))
* **native:** sanitize decoder recursion before run admission ([#748](https://github.com/yeongseon/azure-functions-langgraph-python/issues/748)) ([0e1543c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0e1543ce708a45659f34f8f26d021f153b0877e4))
* **native:** sanitize immediate async stream construction failures ([#753](https://github.com/yeongseon/azure-functions-langgraph-python/issues/753)) ([2f87d22](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2f87d22a737f99984a2f4bbb07ba9beefcab7e32))
* **native:** serialize invoke outputs before reporting completion ([#730](https://github.com/yeongseon/azure-functions-langgraph-python/issues/730)) ([c49068d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c49068d5b44b6ab9177cc8103bffcda20cf87605))
* **observability:** track overlapping spans independently of caller request IDs ([#677](https://github.com/yeongseon/azure-functions-langgraph-python/issues/677)) ([e92df35](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e92df35e9208ee67e1fe67c23be4c164e79adbc5)), closes [#654](https://github.com/yeongseon/azure-functions-langgraph-python/issues/654)
* **openapi:** convert immutable route parameters at the companion-package boundary ([#678](https://github.com/yeongseon/azure-functions-langgraph-python/issues/678)) ([6969c18](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6969c1861c6da7812d0223c941609e5c3794d0e3)), closes [#655](https://github.com/yeongseon/azure-functions-langgraph-python/issues/655)
* **platform:** bound run-lock renewal worker shutdown ([#773](https://github.com/yeongseon/azure-functions-langgraph-python/issues/773)) ([f717e21](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f717e21e8d8321568e071a0675d59958a587fdad))
* **platform:** honor supported RunCreate context and metadata fields ([#672](https://github.com/yeongseon/azure-functions-langgraph-python/issues/672)) ([2335299](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2335299d243fba27c225904552b074ba3a245631)), closes [#649](https://github.com/yeongseon/azure-functions-langgraph-python/issues/649)
* **platform:** propagate state-update run-lock release failures ([#769](https://github.com/yeongseon/azure-functions-langgraph-python/issues/769)) ([f32c822](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f32c822d4f7722808adb448db9a7a7ac27dfdfcf))
* **platform:** release both locks when pre-execution setup fails ([#723](https://github.com/yeongseon/azure-functions-langgraph-python/issues/723)) ([18048e6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/18048e6369a8884d7f6add1782d7748da7556cce))
* **platform:** release both locks when run setup fails ([3f70c48](https://github.com/yeongseon/azure-functions-langgraph-python/commit/3f70c4804e58fdff0fbe107ed6bb9aa0aa88cdb5))
* **platform:** release both locks when run setup fails ([18048e6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/18048e6369a8884d7f6add1782d7748da7556cce))
* **platform:** require shared thread stores with scale-out guards ([#742](https://github.com/yeongseon/azure-functions-langgraph-python/issues/742)) ([8ed54bd](https://github.com/yeongseon/azure-functions-langgraph-python/commit/8ed54bdba73c5abde3beabed8164914f58e6ff8a))
* **platform:** serialize state updates with active graph runs ([#680](https://github.com/yeongseon/azure-functions-langgraph-python/issues/680)) ([9b7b0fe](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9b7b0feb66c9d578c2a12c2d997f32a8f863aa5f)), closes [#657](https://github.com/yeongseon/azure-functions-langgraph-python/issues/657)
* **platform:** surface Azure Table run-lock renewal worker failures ([#729](https://github.com/yeongseon/azure-functions-langgraph-python/issues/729)) ([32597ed](https://github.com/yeongseon/azure-functions-langgraph-python/commit/32597ed96e8eca798146788f943a2764fea2cc9b))
* **platform:** validate configurable before acquiring run locks ([#671](https://github.com/yeongseon/azure-functions-langgraph-python/issues/671)) ([c046c3f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c046c3fc39fcff0f4b5d719ec52f1f164f1caf74)), closes [#648](https://github.com/yeongseon/azure-functions-langgraph-python/issues/648)
* **postgres:** forward None to disable prepared statements ([#666](https://github.com/yeongseon/azure-functions-langgraph-python/issues/666)) ([03fcc8d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/03fcc8d930b93cc139a96446f4a9fa2dd6414bd0)), closes [#643](https://github.com/yeongseon/azure-functions-langgraph-python/issues/643)
* **runtime:** retain thread ownership until cancelled synchronous invokes finish ([#675](https://github.com/yeongseon/azure-functions-langgraph-python/issues/675)) ([5acb9fe](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5acb9fe174621aa2014dc1086bf9d231a12ea804))
* **service-bus:** annotate the trigger handlers with the real message type ([#798](https://github.com/yeongseon/azure-functions-langgraph-python/issues/798)) ([17eec0c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/17eec0cd7487761dcfb865e992a259f1a0205513))
* **service-bus:** bound lock-contention waiting before broker redelivery ([#726](https://github.com/yeongseon/azure-functions-langgraph-python/issues/726)) ([e4f6ee3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e4f6ee3f7e794ce91f4b89b604c28a4921954ffc))
* **stores:** respect Azure Table property limits and retain release failures ([#728](https://github.com/yeongseon/azure-functions-langgraph-python/issues/728)) ([9060ec3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9060ec3be4de3c7e0ed4e4a4386a3af9b31ff056))
* **stores:** retain in-memory run ownership during renewal and updates ([#662](https://github.com/yeongseon/azure-functions-langgraph-python/issues/662)) ([51c4cba](https://github.com/yeongseon/azure-functions-langgraph-python/commit/51c4cbaa8564941849c3d7bbb156dae6483be962))
* **stores:** retry owner-fenced Azure Table run-lock release CAS ([#725](https://github.com/yeongseon/azure-functions-langgraph-python/issues/725)) ([1820d1a](https://github.com/yeongseon/azure-functions-langgraph-python/commit/1820d1afb0efa21bf685d224915d10cc27da71f1))
* **stream:** finish buffered async iterator cleanup before releasing the thread lock ([#673](https://github.com/yeongseon/azure-functions-langgraph-python/issues/673)) ([b9019cd](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b9019cd5024eadd0367a77f160b887a627561233)), closes [#650](https://github.com/yeongseon/azure-functions-langgraph-python/issues/650)
* **streaming:** bind resource ownership to transport execution ([#756](https://github.com/yeongseon/azure-functions-langgraph-python/issues/756)) ([dbfd67c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/dbfd67c3d4050e7704c1924b2585c9b4bdfad2c9))
* **streaming:** close observer spans on terminal-yield and invoke cancellation ([#732](https://github.com/yeongseon/azure-functions-langgraph-python/issues/732)) ([ef72421](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ef72421ff1259700c17314eecb3147be19d96372))
* **streaming:** enforce native client configuration admission policy ([#770](https://github.com/yeongseon/azure-functions-langgraph-python/issues/770)) ([7bf241c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/7bf241c0b1893ef9c1dbc8eedccdefc113315e3a))
* **streaming:** release thread locks when iterator cleanup fails ([#679](https://github.com/yeongseon/azure-functions-langgraph-python/issues/679)) ([6a779c1](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6a779c14989a3fe5942dba242c5359c8c9810af0)), closes [#656](https://github.com/yeongseon/azure-functions-langgraph-python/issues/656)
* **streaming:** retain tokens acquired after request cancellation ([#674](https://github.com/yeongseon/azure-functions-langgraph-python/issues/674)) ([24e9f7e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/24e9f7ec8e0626fef975489fa6c11bce0a83b343))

## [0.12.2](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.12.1...v0.12.2) (2026-10-16)


### Bug Fixes

* **release:** load the certification script by path in installed-wheel tests ([#636](https://github.com/yeongseon/azure-functions-langgraph-python/issues/636)) ([0de28ef](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0de28efb690d019c2c873c3c6ce21f49871eb575))

## [0.12.1](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.12.0...v0.12.1) (2026-10-16)


### Bug Fixes

* **cosmos:** deprecate process-global credential mutation ([#629](https://github.com/yeongseon/azure-functions-langgraph-python/issues/629)) ([6d71c6b](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6d71c6b3524aa82d46647bc0a81385af82712014))
* **examples:** keep primary example dependencies installable ([#634](https://github.com/yeongseon/azure-functions-langgraph-python/issues/634)) ([f937225](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f937225170586fa8b5e7ea4f64b77dfc6bb72da0))
* **examples:** require explicit model modes ([#628](https://github.com/yeongseon/azure-functions-langgraph-python/issues/628)) ([04aa59a](https://github.com/yeongseon/azure-functions-langgraph-python/commit/04aa59af81e01300003630348c4b7472a9bd1bbd))
* **health:** bound readiness checks and await async callbacks ([#627](https://github.com/yeongseon/azure-functions-langgraph-python/issues/627)) ([dd860f5](https://github.com/yeongseon/azure-functions-langgraph-python/commit/dd860f50c909b56be0805ebe5a67eecf39bd5d16))
* **observability:** preserve request IDs across native transports ([#632](https://github.com/yeongseon/azure-functions-langgraph-python/issues/632)) ([4b23fcb](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4b23fcbcba9626846c1cea77b7b345580361026f))
* **platform:** validate the final configured thread store ([#633](https://github.com/yeongseon/azure-functions-langgraph-python/issues/633)) ([adb42f7](https://github.com/yeongseon/azure-functions-langgraph-python/commit/adb42f794c8c5ff3812ac82159ff2a9a1b923eee))
* **runtime:** preserve lock ownership through cancellation ([#626](https://github.com/yeongseon/azure-functions-langgraph-python/issues/626)) ([c3e9e42](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c3e9e429d00b1f5a4b78f783ba2c220cb098b748))

## [0.12.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.11.4...v0.12.0) (2026-10-13)


### Features

* **example:** demonstrate SDK thread state end to end ([#616](https://github.com/yeongseon/azure-functions-langgraph-python/issues/616)) ([0c7ffaa](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0c7ffaa1db44b3d0c20bae77c23968ec4a831b49))
* **observability:** link HTTP runs to Functions trace context ([#608](https://github.com/yeongseon/azure-functions-langgraph-python/issues/608)) ([5570528](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5570528f18338f01cf397bb051c1b8fc8fec1277))
* **streaming:** correlate true-stream errors with request IDs ([#606](https://github.com/yeongseon/azure-functions-langgraph-python/issues/606)) ([19423c2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/19423c2f21ce125c6b3c1eb1bf500dcbff6c232d))


### Bug Fixes

* **observability:** prevent exception details leaking into OTel spans ([#605](https://github.com/yeongseon/azure-functions-langgraph-python/issues/605)) ([6bec972](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6bec972d9fdd937e36fdb290e4fba089322f3a7a))
* **streaming:** reject missing thread IDs for checkpointed graphs ([#602](https://github.com/yeongseon/azure-functions-langgraph-python/issues/602)) ([0491120](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0491120b8a283928d629b6f044600fda7e8abf72))

## [0.11.4](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.11.3...v0.11.4) (2026-10-11)


### Bug Fixes

* **streaming:** expose FastAPI response annotations to worker ([#593](https://github.com/yeongseon/azure-functions-langgraph-python/issues/593)) ([cdaaac4](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cdaaac4cda07fc12c4580ec48fae09e46433411d))

## [0.11.3](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.11.2...v0.11.3) (2026-10-11)


### Bug Fixes

* **streaming:** expose FastAPI request annotations to worker ([#591](https://github.com/yeongseon/azure-functions-langgraph-python/issues/591)) ([842a0de](https://github.com/yeongseon/azure-functions-langgraph-python/commit/842a0de3f80700ed69013ca09c2f6c87ba4a1d57))

## [0.11.2](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.11.1...v0.11.2) (2026-10-11)


### Bug Fixes

* **ci:** enable streaming worker indexing on Linux Consumption ([#589](https://github.com/yeongseon/azure-functions-langgraph-python/issues/589)) ([f32f9ab](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f32f9ab78bb57e96006368d350c0396cff71471f))

## [0.11.1](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.11.0...v0.11.1) (2026-10-11)


### Bug Fixes

* **ci:** repair release gate failures from [#578](https://github.com/yeongseon/azure-functions-langgraph-python/issues/578) and [#580](https://github.com/yeongseon/azure-functions-langgraph-python/issues/580) ([#587](https://github.com/yeongseon/azure-functions-langgraph-python/issues/587)) ([08e53ac](https://github.com/yeongseon/azure-functions-langgraph-python/commit/08e53ac9137ae9b3ef5417e3c97e048e5fbf4581))

## [0.11.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.10.0...v0.11.0) (2026-10-11)


### ⚠ BREAKING CHANGES

* **stores:** custom `ThreadStore` implementations must persist lock ownership/expiry, implement `renew_run_lock`, and accept `owner_token` on release.
* **platform:** Platform search and history requests above `max_platform_result_limit` (default 100) now return structured 422 responses.
* oversized request bodies now return 413 instead of 400, and 422 validation details no longer include human-readable Pydantic messages or rejected values.

### Features

* **auth:** add authorization hooks for thread resources ([#583](https://github.com/yeongseon/azure-functions-langgraph-python/issues/583)) ([220075c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/220075c0466512b019c3f648832498c670e8e588))
* **health:** add opt-in dependency readiness checks ([#585](https://github.com/yeongseon/azure-functions-langgraph-python/issues/585)) ([9619e55](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9619e55ac1e229eeaad628951451f05e2c55eda2))
* **observability:** correlate HTTP errors with run logs ([#581](https://github.com/yeongseon/azure-functions-langgraph-python/issues/581)) ([e3746c5](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e3746c5f2069c0a9731da893b82536d6c68a839c))
* **platform:** bound search and history result limits ([035e2a2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/035e2a27756263f324d1dc1ab9e35c5b18f766ce)), closes [#566](https://github.com/yeongseon/azure-functions-langgraph-python/issues/566)


### Bug Fixes

* sanitize validation failures and return 413 ([ed93e27](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ed93e272296fa013ecfe3af532df119fb1ad58f1)), closes [#565](https://github.com/yeongseon/azure-functions-langgraph-python/issues/565)
* **stores:** fence Azure Table run-lock ownership ([32ade3b](https://github.com/yeongseon/azure-functions-langgraph-python/commit/32ade3bacc80b1231f91f3503eea3a5741381065)), closes [#567](https://github.com/yeongseon/azure-functions-langgraph-python/issues/567)

## [0.10.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.9.4...v0.10.0) (2026-10-07)


### Features

* **python:** require Python 3.11 or newer ([db6ddcb](https://github.com/yeongseon/azure-functions-langgraph-python/commit/db6ddcbe25ef2137213359d0a5707c408280811a))


### Bug Fixes

* **deps:** raise the pydantic floor from &gt;=2.0 to &gt;=2.7.4 ([db6ddcb](https://github.com/yeongseon/azure-functions-langgraph-python/commit/db6ddcbe25ef2137213359d0a5707c408280811a))

## [0.9.4](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.9.3...v0.9.4) (2026-10-05)


### Bug Fixes

* **deps:** align azure-functions floor at 1.21.0 ([#548](https://github.com/yeongseon/azure-functions-langgraph-python/issues/548)) ([b95b866](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b95b8669d4350c11c4528be93f284277c6d1c895))

## [0.9.3](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.9.2...v0.9.3) (2026-10-03)


### Bug Fixes

* **durable:** merge thread_id into non-empty run config ([#535](https://github.com/yeongseon/azure-functions-langgraph-python/issues/535)) ([002c713](https://github.com/yeongseon/azure-functions-langgraph-python/commit/002c713242081a81285c93a3612979295de36ffe))
* **durable:** sanitize backend errors in run status ([#534](https://github.com/yeongseon/azure-functions-langgraph-python/issues/534)) ([589f7dc](https://github.com/yeongseon/azure-functions-langgraph-python/commit/589f7dc600fbfece3006c196b1fd696afc3f01ab))
* **platform:** reject unknown stream modes ([#537](https://github.com/yeongseon/azure-functions-langgraph-python/issues/537)) ([1c0c6e0](https://github.com/yeongseon/azure-functions-langgraph-python/commit/1c0c6e0913b8bd4bb8195fae618f6bab45c99367))
* **platform:** share the thread lock with native routes ([#532](https://github.com/yeongseon/azure-functions-langgraph-python/issues/532)) ([ad3af36](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ad3af36894d994f58d415a7fb44db1430b730e20))
* **streaming:** honor sync mode with SQLite checkpoints ([#536](https://github.com/yeongseon/azure-functions-langgraph-python/issues/536)) ([59dd51d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/59dd51ddf7916d4810526b4836e0728f6c688f00))
* **streaming:** serialize LangChain messages as JSON objects ([#538](https://github.com/yeongseon/azure-functions-langgraph-python/issues/538)) ([db430fa](https://github.com/yeongseon/azure-functions-langgraph-python/commit/db430fada649b643340532504c5ee313a61847fa))

## [0.9.2](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.9.1...v0.9.2) (2026-10-02)


### Bug Fixes

* **ci:** trust the Cosmos emulator certificate ([#523](https://github.com/yeongseon/azure-functions-langgraph-python/issues/523)) ([d2b356f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/d2b356fb9f2e31a1d29aacb65662039996123205))
* **native:** require thread id for checkpointed graphs ([#517](https://github.com/yeongseon/azure-functions-langgraph-python/issues/517)) ([ad225dc](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ad225dcc62fdb58ff95ca00404dc63f37d87db28))
* **streaming:** preserve overflow terminal framing ([#518](https://github.com/yeongseon/azure-functions-langgraph-python/issues/518)) ([d033656](https://github.com/yeongseon/azure-functions-langgraph-python/commit/d0336561d5bd0280f705ac65a45ad7569a79329b))

## [0.9.1](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.9.0...v0.9.1) (2026-10-01)


### Bug Fixes

* **compat:** deprecate Python 3.10 ahead of its removal ([#510](https://github.com/yeongseon/azure-functions-langgraph-python/issues/510)) ([0ba4398](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0ba4398d7b7f1fc52447f795f687fa3acba297ef))
* **streaming:** allow exactly max_stream_events frames ([#511](https://github.com/yeongseon/azure-functions-langgraph-python/issues/511)) ([7a7cfd3](https://github.com/yeongseon/azure-functions-langgraph-python/commit/7a7cfd310054b93475400bcf75e8c0e7319f71ec))

## [0.9.0](https://github.com/yeongseon/azure-functions-langgraph-python/compare/v0.8.2...v0.9.0) (2026-09-29)


### Features

* **app:** reject async-only graphs under platform_compat ([#445](https://github.com/yeongseon/azure-functions-langgraph-python/issues/445)) ([677c4a8](https://github.com/yeongseon/azure-functions-langgraph-python/commit/677c4a853da80759dd1ee802391324f4fb0895a6)), closes [#442](https://github.com/yeongseon/azure-functions-langgraph-python/issues/442)
* **checkpointer:** add native async blob I/O to AzureBlobCheckpointSaver ([#440](https://github.com/yeongseon/azure-functions-langgraph-python/issues/440)) ([5ae92f2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5ae92f2d7e181738412e8a7b00d91c9b7bff3987))
* **deps:** lift azure-functions &lt;2.0.0 cap on Python 3.13+ ([#350](https://github.com/yeongseon/azure-functions-langgraph-python/issues/350)) ([#457](https://github.com/yeongseon/azure-functions-langgraph-python/issues/457)) ([2649047](https://github.com/yeongseon/azure-functions-langgraph-python/commit/26490473214add7ad0093481e80080bf5ce483b4))
* **observability:** add optional OpenTelemetry RunObserver ([#446](https://github.com/yeongseon/azure-functions-langgraph-python/issues/446)) ([86c65c5](https://github.com/yeongseon/azure-functions-langgraph-python/commit/86c65c56c236c292fe45c9783ca807ff24981ecb)), closes [#434](https://github.com/yeongseon/azure-functions-langgraph-python/issues/434)
* optional Durable Functions async run lifecycle ([#408](https://github.com/yeongseon/azure-functions-langgraph-python/issues/408)) ([#453](https://github.com/yeongseon/azure-functions-langgraph-python/issues/453)) ([66b9093](https://github.com/yeongseon/azure-functions-langgraph-python/commit/66b909370cd316eaef19ad1db8466eece3e63162))
* **streaming:** add opt-in true HTTP streaming via StreamingLangGraphApp ([#449](https://github.com/yeongseon/azure-functions-langgraph-python/issues/449)) ([c824020](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c82402024d99702e902ea43fa14cc414793672a8)), closes [#406](https://github.com/yeongseon/azure-functions-langgraph-python/issues/406)
* **triggers:** add Azure Service Bus trigger adapter ([#409](https://github.com/yeongseon/azure-functions-langgraph-python/issues/409)) ([#448](https://github.com/yeongseon/azure-functions-langgraph-python/issues/448)) ([f402d1f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f402d1f97febd40fef452f2f83722797749d2a9c))


### Bug Fixes

* **ci:** correct the repository guard and align stale.yml with the fleet ([#483](https://github.com/yeongseon/azure-functions-langgraph-python/issues/483)) ([cd1f837](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cd1f837d3023bcf67e2858b38d1f67e6e5a1c35e))
* **ci:** run the test matrix on each interpreter, not just Python 3.10 ([#436](https://github.com/yeongseon/azure-functions-langgraph-python/issues/436)) ([2963983](https://github.com/yeongseon/azure-functions-langgraph-python/commit/29639833f43fa4bca232e1c98dd510ce8873ce74)), closes [#427](https://github.com/yeongseon/azure-functions-langgraph-python/issues/427)
* **ci:** stop the changed-file format gate failing open ([#479](https://github.com/yeongseon/azure-functions-langgraph-python/issues/479)) ([cf386b0](https://github.com/yeongseon/azure-functions-langgraph-python/commit/cf386b0bf67a4ee89b6f544cb51229ab59a61d85))
* **ci:** unbreak main — canonical azure/login pin and observability_otel typing ([#475](https://github.com/yeongseon/azure-functions-langgraph-python/issues/475)) ([061e514](https://github.com/yeongseon/azure-functions-langgraph-python/commit/061e514946642af83a746d1202fd06f9cefff160))
* **deps:** drop unsupported semver cooldown keys for github-actions ecosystem ([#455](https://github.com/yeongseon/azure-functions-langgraph-python/issues/455)) ([e929d37](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e929d3768775cbf9e7b846eee8a4b02b4b338730))
* **locks:** make AzureBlobLeaseThreadLock.close() terminal so acquire() after close raises ([#461](https://github.com/yeongseon/azure-functions-langgraph-python/issues/461)) ([b8538ad](https://github.com/yeongseon/azure-functions-langgraph-python/commit/b8538ad33fec7fd1e94bf485c3ae671249b06a5d))
* **templates:** use Conventional Commit prefixes in issue forms ([#487](https://github.com/yeongseon/azure-functions-langgraph-python/issues/487)) ([e37b636](https://github.com/yeongseon/azure-functions-langgraph-python/commit/e37b6360b7a7abc5f610e2a496b6be4e80cb1b04))


### Documentation

* adopt rolling 0.x per-surface stability policy ([#444](https://github.com/yeongseon/azure-functions-langgraph-python/issues/444)) ([2602e06](https://github.com/yeongseon/azure-functions-langgraph-python/commit/2602e062cb5d5289bff634b11649bd591b1333bd)), closes [#426](https://github.com/yeongseon/azure-functions-langgraph-python/issues/426)
* align the contributor contract with the actual configuration ([#481](https://github.com/yeongseon/azure-functions-langgraph-python/issues/481)) ([6eb369d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6eb369dfda9211976faedb6745670aa0a602686f))
* **ci:** state the real azure-functions cap and certification status ([#472](https://github.com/yeongseon/azure-functions-langgraph-python/issues/472)) ([be164c7](https://github.com/yeongseon/azure-functions-langgraph-python/commit/be164c7d69b3b3ac78590554532441b7f3d7f64a))
* **contributing:** correct the release description ([#485](https://github.com/yeongseon/azure-functions-langgraph-python/issues/485)) ([146b35b](https://github.com/yeongseon/azure-functions-langgraph-python/commit/146b35b43d285efba884820814f5e0254f1f8950)), closes [#484](https://github.com/yeongseon/azure-functions-langgraph-python/issues/484)
* **roadmap:** add adoption-first rolling roadmap page ([#410](https://github.com/yeongseon/azure-functions-langgraph-python/issues/410)) ([#451](https://github.com/yeongseon/azure-functions-langgraph-python/issues/451)) ([d44d36c](https://github.com/yeongseon/azure-functions-langgraph-python/commit/d44d36cc8bfacb5787f48009788b233bcdfcdbd1))
* **roadmap:** mark Durable async runs ([#408](https://github.com/yeongseon/azure-functions-langgraph-python/issues/408)) landed; reach expansion checkpoint ([#456](https://github.com/yeongseon/azure-functions-langgraph-python/issues/456)) ([9a58a82](https://github.com/yeongseon/azure-functions-langgraph-python/commit/9a58a82ad12f2b3612349a716dfc2e9ae9d8ad9a))
* **roadmap:** reflect [#350](https://github.com/yeongseon/azure-functions-langgraph-python/issues/350) azure-functions 2.x cap lifted on Py 3.13+ via [#457](https://github.com/yeongseon/azure-functions-langgraph-python/issues/457) ([#458](https://github.com/yeongseon/azure-functions-langgraph-python/issues/458)) ([7589694](https://github.com/yeongseon/azure-functions-langgraph-python/commit/7589694db5cfb2b71a4c78654a0c47bac58e5ea6))
* roll changelog Unreleased into 0.8.2 heading ([ec63741](https://github.com/yeongseon/azure-functions-langgraph-python/commit/ec637419907b41c8c4f14bd4402ef139a3c6db24))
* stop claiming the azure-functions 2.x path is certified ([#480](https://github.com/yeongseon/azure-functions-langgraph-python/issues/480)) ([f5450d7](https://github.com/yeongseon/azure-functions-langgraph-python/commit/f5450d7a15b6a16ea7495f883cad47147fe0fa7f))


### Miscellaneous Tasks

* add hatch-matrix hygiene lint to guard the CI matrix ([#438](https://github.com/yeongseon/azure-functions-langgraph-python/issues/438)) ([8937610](https://github.com/yeongseon/azure-functions-langgraph-python/commit/89376102877c9180c2f1f371d0b1d5c7b0f6de18)), closes [#437](https://github.com/yeongseon/azure-functions-langgraph-python/issues/437)
* adopt release-please and gate PyPI on in-chain Azure e2e ([#495](https://github.com/yeongseon/azure-functions-langgraph-python/issues/495)) ([12519c2](https://github.com/yeongseon/azure-functions-langgraph-python/commit/12519c2c81f2c77b1d5aa57745dcc4a6881a3711))
* allow build/ branch prefix in branch-naming validation ([#454](https://github.com/yeongseon/azure-functions-langgraph-python/issues/454)) ([884b5d1](https://github.com/yeongseon/azure-functions-langgraph-python/commit/884b5d131c7802737dbae3b73ddd3a859e8bfcdd))
* **deps:** align langgraph-sdk max lane to the real &lt;0.5 ceiling ([#443](https://github.com/yeongseon/azure-functions-langgraph-python/issues/443)) ([c84ec2e](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c84ec2e040889b4be2af12461ddd2176109be6a1)), closes [#441](https://github.com/yeongseon/azure-functions-langgraph-python/issues/441)
* **deps:** bump codecov/codecov-action in the github-actions group ([#467](https://github.com/yeongseon/azure-functions-langgraph-python/issues/467)) ([5c59d6d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/5c59d6db7e4b611bb6b3be88881c5cd0012647a7))
* **deps:** bump ruff in the python-dependencies group ([#447](https://github.com/yeongseon/azure-functions-langgraph-python/issues/447)) ([0bfb8e6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/0bfb8e6069fab84bc5040d0696876d170bf54063))
* **deps:** bump ruff in the python-dependencies group ([#462](https://github.com/yeongseon/azure-functions-langgraph-python/issues/462)) ([399c136](https://github.com/yeongseon/azure-functions-langgraph-python/commit/399c136c5e64ac540939ffe8e08a5f06e4909f38))
* **deps:** bump ruff in the python-dependencies group ([#466](https://github.com/yeongseon/azure-functions-langgraph-python/issues/466)) ([c9de4b6](https://github.com/yeongseon/azure-functions-langgraph-python/commit/c9de4b63fa5da99ac63a048dcd17e05aee73b949))
* **deps:** bump the github-actions group with 3 updates ([#463](https://github.com/yeongseon/azure-functions-langgraph-python/issues/463)) ([092a90d](https://github.com/yeongseon/azure-functions-langgraph-python/commit/092a90d9843f649ab578d5a23b481adf646367fe))
* **deps:** certify azure-functions 2.x on Py 3.14 and draft Flex Consumption e2e ([#450](https://github.com/yeongseon/azure-functions-langgraph-python/issues/450)) ([fd814eb](https://github.com/yeongseon/azure-functions-langgraph-python/commit/fd814eb5eeacb8842b0c5d4687ac583d08412905)), closes [#350](https://github.com/yeongseon/azure-functions-langgraph-python/issues/350)
* enforce Ruff formatting in PR quality checks ([#470](https://github.com/yeongseon/azure-functions-langgraph-python/issues/470)) ([3cad811](https://github.com/yeongseon/azure-functions-langgraph-python/commit/3cad811c6b64ccf832afda12594319f9d1de0d11))
* ignore uv.lock ([#491](https://github.com/yeongseon/azure-functions-langgraph-python/issues/491)) ([4e2cb8f](https://github.com/yeongseon/azure-functions-langgraph-python/commit/4e2cb8f0b953512f4980824db3dcc5b7e6dbe492)), closes [#490](https://github.com/yeongseon/azure-functions-langgraph-python/issues/490)
* modernize typing and pin ruff, complete AGENTS.md, unify Azure e2e auth ([#493](https://github.com/yeongseon/azure-functions-langgraph-python/issues/493)) ([6aeb6b4](https://github.com/yeongseon/azure-functions-langgraph-python/commit/6aeb6b44b3862385c4ac76a2fbd2ee612c0a6a62))
* wire and harden the hatch default-env-pin lint ([#452](https://github.com/yeongseon/azure-functions-langgraph-python/issues/452)) ([a2fbf12](https://github.com/yeongseon/azure-functions-langgraph-python/commit/a2fbf12a3e5ee03dd0ab978d70b27e52b25c3425))

## [0.8.2] - 2026-08-14

### ⚙️ Miscellaneous Tasks

- Stop auto-deploying docs to GitHub Pages (#332) 
- Add a wheel-tests tier that runs lib-tests against the built wheel (#326) 
- Adopt Renovate for GitHub Actions bumps (#324) 
- Ignore agent orchestration state (.sisyphus/, .omc/) (#307) 
- *(ci)* Normalize action version-comment labels (#322) 
- Add workflow pin-hygiene lint (#320) 
- Add release-gate workflow drift lint (#316) 
- Normalize release-gate action pins to canonical SHAs (#314) 
- Add tiered pre-publish runtime gate with real-Azure certification (#305) 
- Drop stale noqa directives (#304) 

### 💼 Other

- Bump version to 0.8.2 

### 📚 Documentation

- Consolidate official documentation URL onto yeongseon.dev (#327) 
- Mark package Experimental in README (en/ko/ja/zh-CN) (#309) 
- *(i18n)* Adopt best-effort translation policy with staleness banners (#318) 
## [0.8.1] - 2026-08-11

### 💼 Other

- Bump version to 0.8.1 

### 📚 Documentation

- Update changelog 
- Add Branch Hygiene section to AGENTS.md 
- *(release)* Require cookbook dogfood verification after publish 
- *(endpoint)* Reframe SPEC-pinned wording as an independent convention choice (#303) 
## [0.8.0] - 2026-08-09

### ⚙️ Miscellaneous Tasks

- *(deps)* Cap azure-functions below 2.0.0 (#301) 
- *(deps)* Bump github/codeql-action/analyze from 4.37.4 to 4.37.6 (#298) 
- *(deps)* Bump github/codeql-action/init from 4.37.4 to 4.37.6 (#297) 
- *(deps)* Bump ruff from 0.16.0 to 0.16.1 (#296) 
- *(deps)* Bump codeql-action init+analyze to 4.37.4 atomically 
- *(deps)* Bump ruff from 0.15.22 to 0.16.0 (#290) 
- *(deps)* Bump actions/stale from 10.4.0 to 11.0.0 (#291) 
- Track issue priority via priority:* labels instead of body line (#293) 
- *(deps)* Bump github/codeql-action/init from 4.37.1 to 4.37.3 (#285) 
- *(deps)* Bump actions/checkout from 7.0.0 to 7.0.1 (#287) 
- *(deps)* Bump actions/setup-python from 6.3.0 to 7.0.0 (#286) 

### 🐛 Bug Fixes

- *(deps)* Pin azure-functions to >=1.17,<3 (#300) 

### 💼 Other

- Bump version to 0.8.0 

### 📚 Documentation

- Update changelog 
- Require translation sync in the same PR as English changes (Closes #283) (#284) 
- Align codecov badge slug and renumber SDK endpoint list (#282) 
- Correct azure-functions-db description in ecosystem table (#280) 

### 🚀 Features

- *(endpoint)* Write shared endpoint metadata namespace (#294) (#295) 

### 🚜 Refactor

- *(handlers)* Extract shared native request parser (#278) 
- *(platform)* Extract shared SSE overflow guard in _runs.py (#277) 
- *(platform)* De-duplicate thread route preambles in _threads.py (#276) 
- *(platform)* De-duplicate RunCreate preamble in _runs.py (#275) 
- *(metadata)* Type the langgraph cross-package metadata contract (#274) 
- *(platform)* Extract shared SSE response + stream_mode helpers (#273) 
## [0.7.3] - 2026-07-18

### Diagram

- Add SSE overflow path, thread state machine, and lease-lifecycle diagrams (#267) 

### ⚙️ Miscellaneous Tasks

- *(deps)* Bump github/codeql-action/analyze from 4.36.3 to 4.37.1 (#260) 
- *(deps)* Bump github/codeql-action/init from 4.36.3 to 4.37.1 (#258) 
- *(app)* Dedupe route registration, single-source capability gates, table-driven lazy imports (#270) 
- Document coverage-gate vs compat-smoke split in ci-test.yml (#268) 
- *(deps)* Bump actions/stale from 10.3.0 to 10.4.0 (#259) 
- *(deps)* Bump softprops/action-gh-release from 3.0.1 to 3.0.2 (#261) 
- *(deps)* Bump ruff from 0.15.20 to 0.15.22 (#262) 
- *(deps)* Bump mypy from 2.1.0 to 2.3.0 (#263) 
- *(ci)* Pin action-gh-release to commit SHA and document policy (#246) 
- *(deps)* Bump github/codeql-action from 4.36.2 to 4.36.3 (init+analyze) (#239) 
- *(deps)* Bump actions/checkout from 6.0.3 to 7.0.0 (#232) 
- *(deps)* Bump actions/setup-python from 6.2.0 to 6.3.0 (#234) 
- *(deps)* Bump ruff from 0.15.15 to 0.15.20 (#238) 
- *(deps)* Bump codecov/codecov-action from 6.0.1 to 7.0.0 (#228) 
- *(deps)* Bump github/codeql-action from 4.35.4 to 4.36.2 (#227) 
- *(deps)* Bump actions/checkout from 6.0.2 to 6.0.3 (#226) 
- *(deps)* Bump ruff from 0.15.12 to 0.15.15 (#225) 
- *(deps)* Update langgraph-sdk requirement (#224) 
- *(deps)* Bump actions/stale from 10.2.0 to 10.3.0 (#220) 
- *(deps)* Bump codecov/codecov-action from 6.0.0 to 6.0.1 (#219) 
- *(deps)* Bump mypy from 2.0.0 to 2.1.0 (#218) 

### 🐛 Bug Fixes

- *(app)* Default auth_level to FUNCTION; align Alpha maturity claims (#243) 
- *(ci)* Bypass SSL verification for Cosmos emulator in create_cosmos_checkpointer 

### 💼 Other

- Bump version to 0.7.3 

### 📚 Documentation

- Update changelog 
- Consolidate thread-lock API, SSE semantics, and RunCreate status mapping (#266) 
- Add discoverability metadata (pepy badge + llms.txt) (#272) 
- Document Release Process in AGENTS.md (#255) 
- *(locks)* Warn that AzureBlobLeaseThreadLock does not renew Azure Blob leases (#248) 

### 🚀 Features

- *(locks)* Add background auto-renewal to AzureBlobLeaseThreadLock (#250) 
- *(locks)* Pluggable ThreadLock backend with Azure Blob lease implementation (#244) 
## [0.7.2] - 2026-05-14

### ⚙️ Miscellaneous Tasks

- *(release)* Fix changelog template and decouple version test from literals 

### 💼 Other

- Bump version to 0.7.2 

### 📚 Documentation

- Update changelog 
## [0.7.1] - 2026-05-12

### ⚙️ Miscellaneous Tasks

- *(examples)* Sync requirements pins and remove pre-release notes for v0.7.1 (#216) 
- *(release)* Prepare v0.7.1 with documentation parity fixes (#215) 
- *(cosmos)* Move cosmos integration to scheduled + workflow_dispatch only (#206) 
- *(table)* Azurite-backed integration tests + route_prefix docstring (#199) 
- *(deps)* Bump mypy from 1.20.2 to 2.0.0 (#193) 
- *(deps)* Bump github/codeql-action from 4.35.2 to 4.35.4 

### 🎨 Styling

- Fix lint and typecheck errors (#194) 

### 🐛 Bug Fixes

- *(handlers)* Validate thread_id via validate_thread_id in _extract_thread_id 
- *(handlers)* Prevent lock cleanup race and metadata path double slash 
- *(handlers)* Harden native endpoints — configurable type guard, lock cleanup, route normalization 

### 📚 Documentation

- *(checkpointers)* Note Cosmos Managed Identity is unsupported by upstream (#208) (#214) 
- *(readme)* Clarify LangGraphApp.route_prefix is metadata-only (#207) (#213) 
- *(stores)* Document reset_stale_locks projection/ETag skip behavior (#210) (#212) 
- *(readme)* Note native endpoint thread lock is not distributed (#209) (#211) 
- *(readme)* Translate health_auth_level ANONYMOUS-default warning into ko/ja/zh-CN (#205) 
- *(examples)* Add explicit health_auth_level to production examples 

### 🚀 Features

- *(app)* Add health_auth_level param; fix Makefile cleanup; add Table integration tests 

### 🧪 Testing

- *(stores)* Assert projection query returns usable ETag against Azurite (#204) 
## [0.7.0] - 2026-05-05

### ⚙️ Miscellaneous Tasks

- Bump version to 0.7.0 and update CHANGELOG 
- *(deps)* Bump mypy from 1.20.1 to 1.20.2 (#137) 
- Apply ruff format, fix description and docs for examples (#171) 
- *(deps)* Bump ruff from 0.15.10 to 0.15.12 (#166) 

### 🐛 Bug Fixes

- Resolve mypy errors in cosmos helper tests 
- *(checkpointers)* Align cosmos helper with upstream CosmosDBSaver API 
- Resolve ruff lint errors (import sorting, unused variable) 
- *(checkpointers)* Use exact version range in cosmos import error message 
- *(checkpointers)* Align cosmos dependency with actual upstream package name 
- Remove leftover Python 3.11 and DefaultAzureCredential references in cosmos example 
- *(checkpointers)* Make close_cosmos_checkpointer idempotent and harden CI 

### 📚 Documentation

- Fix ecosystem table names, badges, and Part of intro line 
- Mark cookbook as dogfood, fix ecosystem table description 
- *(examples)* Add Managed Identity walkthrough for Blob + Table backends (#165) 
- *(retention)* Clarify delete_old_checkpoints leaves orphaned channel value blobs (#154) (#159) 

### 🚀 Features

- *(checkpointers)* Add close_cosmos_checkpointer cleanup helper 
- *(checkpointers)* Add safe garbage collection for orphaned Azure Blob channel values (#153) (#160) 
- *(stores)* Add reset_stale_locks() to AzureTableThreadStore (#170) 
- *(checkpointers)* Add experimental Cosmos DB checkpointer helper (#169) 
- *(stores)* Add AzureTableThreadStore.from_table_client factory (#161) 
- *(checkpointers)* Add Postgres and SQLite DB checkpointer DX helpers (#163) 

### 🧪 Testing

- Raise coverage to 95%+ and enforce via AGENTS.md and pyproject.toml 
- *(checkpointers)* Add Cosmos DB emulator integration tests (#167) 
## [0.5.4] - 2026-04-27

### 🐛 Bug Fixes

- *(packaging)* Rename PyPI distribution back to azure-functions-langgraph 

### 📚 Documentation

- Update changelog 
## [0.5.3] - 2026-04-26

### ⚙️ Miscellaneous Tasks

- *(deps)* Pin langgraph to >=1.0,<2.0 with min-version CI compat job (#145) (#152) 

### 🐛 Bug Fixes

- *(stores)* Add atomic run lock to ThreadStore for safe concurrent runs (#142) (#149) 
- Declare wheel packages explicitly for hatchling (#138) 

### 💼 Other

- Bump version to 0.5.3 

### 📚 Documentation

- Update changelog 
- *(examples)* Add platform-SDK, persistent storage, OpenAPI, auth, and curl examples (#144) (#151) 
- Add per-feature SDK compatibility matrix (#141) (#148) 
- Clarify buffered SSE behavior for all stream endpoints (#147) 
- Drop stale beta version and fix metadata API name in READMEs (#146) 
- *(agents)* Add Issue Conventions section to AGENTS.md 

### 🚀 Features

- *(checkpointers)* Add retention helpers and document scale envelope (#143) (#150) 
## [0.5.2] - 2026-04-17

### ⚙️ Miscellaneous Tasks

- *(deps)* Bump softprops/action-gh-release from 2 to 3 
- *(deps)* Bump mypy from 1.20.0 to 1.20.1 
- *(deps)* Bump actions/upload-artifact from 7.0.0 to 7.0.1 
- *(deps)* Bump github/codeql-action from 4.35.1 to 4.35.2 
- *(deps)* Bump actions/github-script from 8.0.0 to 9.0.0 
- Update repo references for azure-functions-{feature}-python naming convention 
## [0.5.1] - 2026-04-10

### ⚙️ Miscellaneous Tasks

- Align config and docs with canonical DX Toolkit template (#128) 
- *(deps)* Bump ruff from 0.15.8 to 0.15.10 (#124) 

### 💼 Other

- Bump version to 0.5.1 

### 📚 Documentation

- Update changelog 
- Add ecosystem table to README 
- Add llms.txt for LLM-friendly documentation (#120) (#121) 

### 🚀 Features

- Add toolkit metadata convention support 

### 🚜 Refactor

- Rename metadata attr to _azure_functions_metadata (#130) 
## [0.5.0] - 2026-04-06

### Enhancement

- Review and tighten default auth_level (#97) 

### ⚙️ Miscellaneous Tasks

- Prepare v0.5.0 release — complete CHANGELOG (#118) 

### 🐛 Bug Fixes

- Resolve MkDocs strict-mode failures for nav, anchors, and links (#116) 
- Suppress bandit B311 false positive for non-security random usage (#88) 
- Apply Oracle PR review — deep immutability, regression test, docs sync 
- Switch Mermaid fence format to fence_div_format for rendering 

### 📚 Documentation

- Rewrite deployment guide for developer-friendly Azure Functions experience 
- Update README translations for OpenAPI removal (#99) 
- Update usage and deployment docs for OpenAPI removal (#99) 
- Update DESIGN.md and architecture docs for OpenAPI removal (#99) 
- Update CHANGELOG with breaking change for deprecated OpenAPI removal (#99) 
- Add Azure deployment verification note to README (#111) 
- Add Azure-verified sample output and update upgrade notes (#110) 
- Add comprehensive deployment guide with Azure provisioning and endpoint verification (#73) (#108) 
- Add production hardening guide (#105) 
- Add concurrency constraints, scale envelopes, SSE clarification, and non-goals (#90, #92, #93, #98, #100) (#103) 
- Add SDK compatibility policy and contract tests (#91) (#102) 
- Apply Oracle review fixes for PR #85 
- Restructure README and DESIGN.md for ecosystem positioning 
- Pin Mermaid JS version and add site_url 
- Fix DESIGN.md title and architecture factual accuracy (#77) 
- Fix architecture doc inaccuracies from Oracle post-merge review 
- Standardize architecture docs with Mermaid diagrams, Sources, and See Also 

### 🚀 Features

- Add CloneableGraph protocol and refactor _get_threadless_graph (#95, #96) 
- Add openapi bridge module for ecosystem integration 
- Add metadata dataclasses with immutable snapshot API 

### 🚜 Refactor

- Remove deprecated OpenAPI endpoint and _build_openapi() method (#99) 
- Split platform/routes.py into resource modules (#89) (#101) 

### 🧪 Testing

- Update existing tests for v0.5.0 compatibility 
## [0.4.0] - 2026-04-05

### 📚 Documentation

- Update documentation and release v0.4.0 (#62) 

### 🚀 Features

- Add Azure Table Storage ThreadStore (#59) (#69) 
- Add Azure Blob Storage checkpoint saver (#60) (#68) 
- Add thread state update and history endpoints (#57, #58) 
- Add threadless runs (POST /runs/wait, POST /runs/stream) (#53) (#66) 
- Add POST /threads/search and /threads/count endpoints (#55) (#65) 
- Add PATCH/DELETE /threads/{thread_id} endpoints (#54) (#64) 
- Add POST /assistants/count endpoint and name filter (#56) (#63) 

### 🧪 Testing

- Add persistent storage integration tests (#61) 
## [0.3.0] - 2026-04-04

### Release

- V0.3.0 — Platform API Compatibility Layer (#52) 

### 📚 Documentation

- Update all documentation for v0.2.0 release (#43) 
- Update README.md for v0.2.0 release (#30) 

### 🚀 Features

- Input validation and request size limits (#40) (#49) 
- Platform-compatible SSE streaming format (#39) (#48) 
- LangGraph Platform API compat route layer (#38) (#47) 
- Add ThreadStore protocol and InMemoryThreadStore (#46) 
- Add Platform API Pydantic contracts (#36) (#45) 

### 🚜 Refactor

- Extract handlers into _handlers.py and create platform/ subpackage (#44) 

### 🧪 Testing

- Langgraph_sdk compatibility tests (#42) (#51) 
- Integration tests with real LangGraph graphs (#41) (#50) 
## [0.2.0] - 2026-04-04

### Release

- V0.2.0 — Milestone 1 complete (#29) 

### ⚙️ Miscellaneous Tasks

- Add release automation workflow (#27) 
- *(deps)* Bump mypy from 1.19.1 to 1.20.0 (#1) 
- *(deps)* Update pytest-asyncio requirement (#2) 
- *(deps)* Bump github/codeql-action from 4.34.1 to 4.35.1 (#3) 
- *(deps)* Bump ruff from 0.15.7 to 0.15.8 (#4) 

### 🐛 Bug Fixes

- Sanitize graph failures and refine OpenAPI graph paths (#16) 
- Add TYPE_CHECKING import so mkdocstrings can discover LangGraphApp (#14) 
- Warn when anonymous auth is used in production (#13) 
- Return 501 for stream requests on invoke-only graphs (#12) 
- Add bounded buffering for stream responses (#11) 
- Align OpenAPI paths with registered route templates (#10) 

### 🚀 Features

- Export StateResponse and StatefulGraph in public API (#28) 
- Re-export contracts and protocols from package root (#26) 
- Add state endpoint for thread state retrieval (#24) 
- Add per-graph auth_level override (#23) 
- Add standalone deployable example with Oracle review fixes 
- Initial release of azure-functions-langgraph 0.1.0a0 

### 🧪 Testing

- Raise coverage to 98% with 102 tests, set fail_under=90 (#25) 
<!-- generated by git-cliff -->
