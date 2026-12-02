# Official LangGraph Python source inventory

**Initial static census, not complete runnable-example compatibility coverage.**
This inventory makes unverified material visible without claiming it works on
Azure Functions. It advances [the inventory issue](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1110);
the known gaps below mean that issue remains open.

## Files and validation

- `enumeration.json`: schema version 1; eight pinned source snapshots, extraction
  roots/rule, licenses, and 1,617 content-hashed occurrences.
- `inventory.json`: schema version 1; 1,430 deduplicated Python unit records,
  classification metadata, follow-up categories, historical evidence and gaps.
- `archived_sources.json`: separate historical-source register, including two
  archived repositories not yet enumerated.

Run from the repository root:

```bash
make official-inventory
make official-inventory-check
make test
```

The validator rejects malformed/missing fields, unknown statuses, duplicate IDs
and content identities, dropped or multiply accounted source occurrences,
digest changes, dangling evidence, and verified claims without evidence bound
to the same entry, content digest, revision and verification level. Substituted
evidence cannot establish original-example verification. The inventory pins the
enumeration file's SHA-256, so changing the census requires an explicit refresh.
This checks references and relationships, not the truth of remote evidence.

To independently re-extract any source, clone its repository, check out its
recorded full revision, and pass that clean checkout:

```bash
make official-inventory-source INVENTORY_ARGS='docs /path/to/clean/docs-checkout'
```

The command fails on a wrong revision, dirty checkout or any extraction delta.
It never executes upstream code or contacts a provider. Regular tests are
offline; this target does not introduce a workflow or release gate.

## Source selection and extraction

The [current overview](https://docs.langchain.com/oss/python/langgraph/overview)
links to the [documentation source](https://github.com/langchain-ai/docs).
The `python-units-v1` rule includes all Python fences in `src/oss/langgraph`,
recursively follows imported MDX snippets, and retains each sync, async, backend
or provider fence as a separate occurrence. The maintained LangGraph 101,
LangChain Academy, Agents from Scratch and LangGraph Essentials source roots
are explicitly pinned in the census. The old LangGraph `examples` directory
is archival according to its README and is recorded separately from current
guidance. Historical pins for the two existing adaptations are also retained;
current snippets do not inherit their evidence automatically.

Python files are whole units. Each nonempty notebook code cell is retained,
along with an ordered notebook assembly; Markdown, outputs and empty cells are
not executable units. Install/magic cells and incomplete Python fragments are
retained rather than silently filtered. A declared assembly records the basic
example's three historical source snippets in their documented order.

Deduplication normalizes CRLF, trailing whitespace and outer blank lines only;
Python indentation is preserved. SHA-256 identifies code, and every original
location remains attached. No upstream code or notebook output is copied here.
The rule includes support/setup code conservatively: an occurrence is not a
promise of an independently runnable program.

## Status and historical evidence

The only allowed statuses are `unverified`, `baseline-only`, `local-host verified`,
`Azure verified`, `substituted/partial`, `blocked`, and `unsupported`.

- `official-langgraph-basic`: **Azure verified**, only for the historical
  three-snippet graph and the one-off 2026-11-26 deployment recorded in its
  README. Published adapter 0.14.2, Flex Consumption, Python 3.11, koreacentral;
  native invoke and buffered stream only, not a release certification.
- `official-langgraph-conversation`: **substituted/partial**. Its evidence records
  local host and one-off Azure continuity/isolation, but a fake model, Blob
  instead of Postgres and invoke instead of v3 events. Claude/Postgres and
  original streaming parity remain unverified. No restart/scale claim.
- All other content records: **unverified**, with an explicit reason. Static
  imports, credentials and model names are hints, not execution evidence.

The evidence records link the existing READMEs and bind exact upstream revisions
and content hashes. Existing checker scope remains unchanged in
`scripts/certify_primary_examples.py`; the verification-level explanation is in
[`docs/testing.md`](../../docs/testing.md#example-verification-levels).

## Follow-up priorities and remaining work

Start with the [shared parity runner](https://github.com/yeongseon/azure-functions-langgraph-python/issues/1111),
then original-provider/backend memory, interrupt/resume, Functional API and
streaming coverage. Branching/parallelism/subgraphs, fault recovery, tools and
real applications have their own follow-ups. Each record maps to the existing
issue for its category; lexical routing is provisional, not a new backlog rank.
The later CI, public matrix and consolidation issues remain separate work.

`known_gaps` is authoritative and machine-readable. In particular:

- Complete runnable scenario/variant assembly and semantic review are unfinished.
  Most fences/cells are not standalone apps. Inputs and behavioral oracles need
  review rather than invented expected values.
- Lexical dependency/model/backend/credential hints are incomplete; **empty arrays
  mean not detected, never no requirement**. No new unit was executed.
- Cross-product/transitive links into LangChain integrations/concepts, Deep
  Agents, LangSmith and external repositories are not exhaustively followed.
- Official organization-wide tutorial discovery is not exhaustive. Two additional
  archived repositories have known unenumerated units and unresolved licenses.

Refresh by re-extracting pinned clean sources, reviewing added/removed occurrences,
updating the census digest, classifying every new content identity, and checking
evidence bindings. Do not remove an occurrence just because execution is blocked;
retain it with a reason and follow-up. Full closure of the inventory issue requires
resolving the runnable-scenario and metadata gaps, not just passing this validator.
