# AGENTS.md

## Purpose
`azure-functions-langgraph` is a thin Azure Functions deployment adapter for existing LangGraph Python graphs and Functional API entrypoints, not a graph runtime or LangGraph Platform replacement. The primary product goal is upstream API and behavioral compatibility with minimal hosting wiring.

## Repository Identity

- Project: `azure-functions-langgraph`
- Project type: Python library
- Runtime scope: Azure Functions Python v2 programming model
- Minimum supported Python: `3.11`
- Packaging: `pyproject.toml` with Hatch

## Read First
- `README.md`
- `PRD.md` (product boundary)
- `DESIGN.md` (upstream API compatibility design)
- `CONTRIBUTING.md`
- [Adoption-first roadmap](https://github.com/yeongseon/azure-functions-langgraph-python/issues/410) (current execution order)

## Working Rules

### Product scope
- Prioritize unchanged upstream graph execution and the minimal install-to-invoke/deploy path. Fix reproduced adapter gaps rather than modifying official graph logic or silently substituting upstream behavior.
- Use the seven selected official scenarios as the bounded compatibility baseline, plus one focused LangChain and one Deep Agents adoption probe. Reuse the existing runner and consolidate redundant custom examples and tests; do not expand catalogs or create standalone infrastructure without a concrete unmet user or safety need.
- Before implementing a public contract, compare upstream API behavior to current adapter source and challenge the design for gaps, security boundaries and unnecessary abstractions. Verify direct versus hosted behavior rather than treating passing internal tests as upstream parity. Keep planned and verified support separate.
- Keep existing security, checkpoint integrity, contributor reservations and required release gates. Defer discretionary feature expansion, including optional Platform compatibility expansion, unless justified by the current roadmap or a maintainer decision.

### Rolling release policy
- Maintain this adapter on the rolling 0.x release line. Do not introduce a future major-version launch target, readiness gate, milestone, deadline or release commitment in issues, PRs, roadmaps, docs or agent plans. Prioritize concrete user impact, upstream API parity, security and verified behavior instead.
- Distinguish adapter package releases from named upstream dependency versions (for example, `langgraph==1.0.0`) and protocol/output versions (`version="v1"`, `version="v2"`). Keep accurate dependency constraints, test evidence and compatibility details; never remove or change them merely to satisfy wording policy.
- Before saving issue/PR content or reviewing a diff, check new release-related wording for this distinction and correct stale target language in the affected scope. Use the existing review and triage process; do not add a dedicated test or CI gate for wording. Any change to the rolling release policy requires an explicit maintainer decision.

### Contributor-reserved issues

- **Reserved for outside contributors:** An issue labeled `good first issue` or `help wanted`, or already assigned to or actively claimed by an external contributor, is reserved for human-led outside work, including AI-assisted contributions directed and reviewed by that contributor. Unlabeled, unclaimed issues are not automatically reserved.
- **Owner and automation exclusion:** The repository owner, maintainer-operated coding agents, bots, and scheduled backlog-cleanup work must not claim, self-assign, implement, open competing PRs for, close, silently re-scope, or remove the reservation labels from reserved issues. General instructions to "clear the backlog", "fix all issues", or "prepare a release" do **not** waive this restriction.
- **Check before working:** Inspect issue labels, Assignees, comments, and existing/open linked PRs before any maintainer-driven or automated implementation. If work is reserved or someone is already contributing, stop the overlapping implementation. Do not reclaim work, unassign people, or expire a claim automatically.
- **External contributors:** For external contributor coordination and submission guidance, see [CONTRIBUTING.md: Contributor-reserved issues](CONTRIBUTING.md#contributor-reserved-issues).
- **Maintainer role:** Maintainers may clarify requirements, perform non-destructive triage, offer help, run protected checks, review and merge external PRs, and manage assignments after coordinating with contributors.
- **Issue-specific exception only:** Changing a reservation requires an explicit maintainer decision recorded on the **specific issue**, after checking current claims/PRs and agreeing on a handoff with any active contributor. A broad automation or backlog request never counts. Do not silently remove labels or close a reserved issue.
- These are human/agent workflow rules, not GitHub permission enforcement. Existing CI, review, release and branch protection rules still apply.


### Test Coverage
- Maintain test coverage at **95% or above** for committed changes and PRs.
- For optional local verification, run `make cov` (or `"${HATCH:-hatch}" run pytest --cov --cov-report=term-missing -q`); required GitHub CI remains authoritative.
- Any PR that drops coverage below 95% must include additional tests to compensate.
- Runtime code must remain compatible with Python 3.11+.
- Public APIs must be fully typed.
- Graph registration must remain protocol-based — accept any object satisfying `LangGraphLike`, not just `CompiledStateGraph`.
- Keep documentation examples, app behaviour, and tests synchronized.
- Bumping version is automatic — Release Please updates `__version__` in the Release PR, and the public-API test reads it back via `importlib.metadata.version(...)` so no test edits are needed.

### Test suite maintainability
- Before adding a test, identify the distinct public behavior, user-visible regression, failure mode or required local verification it protects. Prefer extending an existing case or fixture over creating a parallel test module; retain independently meaningful transport, version, state, concurrency and checkpoint differences.
- Use representative parameter sets rather than redundant Cartesian products. Avoid testing incidental implementation details or adding a second assertion of the same contract solely to increase coverage. Simplify repeated setup and maintainer-tool checks only when equivalent protection remains.
- In ordinary PR review, explain material increases in test count or runtime using collected cases, existing pytest duration reports and the behavior protected. For test-only consolidation, show before/after evidence and identify retained coverage. No arbitrary test-count ceiling, separate audit framework or mandatory new CI job.
- Preserve the existing coverage floor, compatibility, security, applicable integration and release gates. Do not remove tests solely because another repository has similar tests. Keep this repository independently buildable, testable and releasable; do not add a shared test repository, central CI or cross-repository testing dependency.

### Documentation & Translations
- English (`README.md`) is the **canonical** source of truth for all documentation. Translated READMEs (`README.ko.md`, `README.ja.md`, `README.zh-CN.md`) are **best-effort**, community-maintained, and may lag the English source.
- Translation sync is **not** required in the same PR as an English change, and a PR is **never** blocked by translation drift. Update translations opportunistically; when you do, keep them faithful to the current English source.
- Each translated README carries a staleness banner linking back to the canonical English README. Keep that banner in place so readers always know the translation may be out of date.

## PR review outcomes (common decision rules)

Apply the same outcome rules to human-authored and AI-assisted PRs. Review the actual diff, linked issue, compatibility, tests, documentation, safety and risks on the **current head commit**.

- **`APPROVE`** when the reviewed code has no substantive blocking finding. An optional improvement may be suggested in the approval; do not leave a clean external PR at `COMMENT` solely because of non-blocking polish. Re-evaluate if the head changes.
- **`REQUEST_CHANGES`** for a concrete must-fix correctness, regression, test, compatibility, security, safety or policy finding. Point to the affected code and an observable failure/acceptance condition; re-review after a fix.
- **`COMMENT`** for a question, preliminary/undecided review, or a non-decisional note. For a PR authored by the same GitHub account, GitHub self-approval is unavailable: record review findings honestly instead of manufacturing an independent approval.
- **Approval is not CI or workflow authorization.** A code review may be approved before CI finishes, but `action_required`, pending, failed, stale, skipped required checks or a workflow awaiting an external-contributor run authorization are **not** passing CI. The workflow-run authorization is separate from a PR `APPROVE`.
- **Merge only after all applicable gates.** Check required statuses on the final head, unresolved threads, repository-specific integration/security/independent-review requirements, protected paths and the maintainer's explicit merge decision. AI/bot output is advisory, never human approval or executed-test evidence. An approval never waives a release/publishing gate, permits admin bypass of failing checks, or authorizes automatic merging of security/workflow changes.

This section standardizes review **outcomes**, not branch protection, required reviewer counts, contributor reservations, release cadence or project-specific safety gates.

## Unified PR Review and Merge Policy

Agents must not request or re-request GitHub Copilot code review on pull requests,
including after new pushes. Do not wait for a Copilot review before merging.

Use the same criteria for human-authored and AI-assisted changes,
including OpenCode, Codex, Claude Code, ChatGPT, Copilot and other agents.
No tool-specific AI review, design consultation or automated approval is
required by policy. Agents do not need to run an Oracle or similar
consultation as a step before opening or merging a PR.

1. Keep one focused PR with tests, docs and honest validation evidence.
2. Treat required **GitHub CI** checks on the final code state as
   authoritative. Local tests are encouraged but not an extra merge
   gate. Preserve the current type checks, coverage, security, runtime
   compatibility, Azure tests and release requirements. CI runner type
   is not prescribed here.
3. Review correctness, regression risk, scope, security, and API
   compatibility. Any AI review output is **advisory** only, never human
   approval or test evidence.
4. Confirm final required checks and resolve or disposition defects.
   The responsible maintainer decides whether to merge. Changes to
   credentials, workflow permissions or publishing receive independent
   high-risk assessment.

## Issue Conventions

Choose whether an issue is needed using [CONTRIBUTING.md — Issue or direct PR?](CONTRIBUTING.md#issue-or-direct-pr); the contributor-reserved protections above apply to either path.

Follow these conventions when opening or editing issues in this repository.

### Repository scope

- Explain the problem, proposed work, acceptance criteria, and priority using
  verified evidence and user impact in this repository.
- Apply reusable ideas to this repository's actual code, configuration, and
  conventions. Another project's policy or implementation is not evidence that
  the same requirement applies here.
- Remove copied project names, issue links, process labels, and release
  assumptions that are unrelated to the requested work.
- Keep relevant technical evidence and source attribution, including actual
  dependencies, integrations, upstream defects, and official documentation.
  Explain the relationship and the work owned by this repository. Apply the
  same local-evidence requirement to explicitly requested comparisons.
- Before creating or editing an issue, search for duplicates and review every
  project name and repository link in the title and body. The issue must be
  understandable without following an unrelated project's issue or policy.
- After saving, fetch the issue again and verify the saved title, body, and
  labels before reporting completion. Apply these checks to issues created
  through the API or CLI as well as through the issue forms.

### Title

Titles for issues, pull requests, and commits follow the **Title Convention** in [`CONTRIBUTING.md`](CONTRIBUTING.md#title-convention), the single source of truth for the format and the allowed types.

### Readable issue references

Do not identify checklist items, acceptance items, work items or rows by number
or unexplained code in issue titles, bodies or comments. Write what the item is
in plain words; link the issue by number only for context. The same rule applies
to pull requests, commit messages, documentation and code comments.

### Body

Use the following sections, in order, omitting any that do not apply:

```
## Context
What problem this issue addresses and why now. Note the target release (e.g. vX.Y.Z) here if known.

## Acceptance Checklist
- [ ] Concrete, verifiable items.

## Out of scope
- Items intentionally excluded, with links to the issues that track them.

## References
- Relevant issues, PRs, ADRs, official documentation, and documented dependencies or integrations.
```

### Labels

- Apply at least one type label: `bug`, `enhancement`, `documentation`, or `chore` (`ci`, `test`, `question` where they fit).
- Every new issue gets `needs-triage` (issue forms and the `Triage new issues` workflow add it automatically; add it yourself when creating issues programmatically). **Do not remove it until validity, duplicate checks, repository scope, type, priority, and size have all been confirmed and saved.**
- Priority uses exactly one of the exact GitHub label names `priority: critical` / `priority: high` / `priority: medium` / `priority: low` (lowercase values; a space follows the colon). Never write P0/P1/P2.
  - `critical` — fix now: security issue, data loss, broken released package, or blocked release pipeline.
  - `high` — address before the next planned release; serious impact or no reasonable workaround.
  - `medium` — normal planned work; a workaround exists or scope is limited.
  - `low` — opportunistic polish or non-urgent improvement.
- Priority may be provisional while `needs-triage` is present. An external contributor without label permissions should describe urgency in the issue body.
- Give each actionable issue exactly one effort label using the **exact case-sensitive GitHub label names**: `size: XS` (up to half a working day), `size: S` (about one working day), `size: M` (about two to three working days), `size: L` (about four to five working days), or `size: XL` (more than five working days). Include implementation, tests, CI and docs in the estimate. These are estimates, not deadlines. Split independent or multi-concern work into focused repository-specific issues; retain `size: XL` only when a cohesive task cannot reasonably be split and its scope is justified. For umbrella trackers, size the tracking work itself, not the sum of child issues, and size each child independently.
- Completing triage is a deliberate maintainer/authorized-agent action: verify the issue is actionable, not a duplicate, has its appropriate type/area labels, **one `priority:*` and one `size:*` label**; then remove `needs-triage`. If any decision remains uncertain, leave `needs-triage` and record what is missing. Do not remove it merely because a priority label was assigned.
- Each triage pass must re-evaluate the **entire open-issue backlog in this repository** (not just the newest issue) for relative urgency, impact, release blockers, dependencies, duplication, and effort. Keep priorities consistent, adjust stale priority/size labels when evidence or scope changes, and state which issues should be addressed first. Reapply `needs-triage` if a material scope change invalidates a prior assessment.
- Use exactly one label from the four `priority: ...` values and one from the five `size: ...` values per actionable open issue. Priority is based on impact/urgency, not size; a small security defect may outrank a large enhancement. Do not introduce a separate ranking, project board, or shared cross-repository tracker.
- Add `area:*` labels when they exist in the repository.
- Use `blocker` only when the issue blocks a release.
- There is no work-in-progress label. Open unfinished pull requests as Draft PRs, and link the issue with `Fixes #N` so its in-progress state shows on the issue.

### Umbrella issues

When splitting a large piece of work into focused issues, keep the umbrella open as a tracker that links each child issue with a checkbox; close it once every child is closed or explicitly deferred.

## Validation
- `make test`
- `make lint`
- `make typecheck`
- `make build`

## Release Process

Three tools, one job each. Nothing else participates.

| Tool | Owns |
|---|---|
| **Release Please** | version decision, `__version__`, `CHANGELOG.md`, Release PR, tag, GitHub Release |
| **GitHub Actions** | verification, real-Azure e2e, PyPI publish |
| **Hatch** | building the Python package (reads `__version__` from `src/azure_functions_langgraph/__init__.py`) |

- **Do NOT manually edit version strings, `CHANGELOG.md`, `.release-please-manifest.json`, or tags.** Release Please owns all of them. The public-API test reads `__version__` against `importlib.metadata.version(...)`, so no test changes are needed when bumping.
- Releases are driven by **Conventional Commits** on `main`, but only **user-facing** types cut one: `fix:` → patch, `perf:`/`revert:` → patch, `feat:` → minor, `feat!:`/`fix!:`/`BREAKING CHANGE:` → breaking. The rolling `0.x` release policy uses `bump-minor-pre-major` to keep breaking changes on the minor release line.
- **`docs:`, `ci:`, `chore:`, `test:`, `build:`, `style:` and `refactor:` do not cut a release.** They are marked `"hidden": true` in `release-please-config.json`, which keeps them out of `CHANGELOG.md`; when a batch of commits contains nothing else, the release notes render empty and Release Please logs `No user facing commits found since <sha> - skipping` and opens no Release PR. Merging such a PR and seeing no version change is the intended outcome, not a broken pipeline. A breaking change still releases whatever its type is.
- There are **no release Makefile targets**. `make release-*`, `make changelog`, `make tag-release`, and `make publish-pypi` were deleted; a local `hatch publish` would have skipped every gate below.

### Release cadence (maintainer decision)

- **Normal:** merge at most one planned Release Please release PR per week,
  and only when meaningful user-facing changes are verified and ready.
  Skip empty weeks. An open Release PR is a candidate, **not** a timer or
  permission to publish immediately.
- **Urgent exception:** orchestration corruption or stuck runs, security/lease hazards affecting production, or failed tagged candidate. Record
  actual user impact and why waiting is unsafe in the Release PR. Never
  apply an automated cooldown to a justified security/hotfix release.
- Before merging a routine release, review the latest **actually published
  PyPI version** (not merely the GitHub Release), grouped features/fixes,
  pending corrective work, migration implications and certification.
  For this repository, explicitly verify durable orchestration state/cancellation, checkpoint fencing limitations and long-running workflow compatibility.
- Release Please alone controls version, changelog, release PR and tags.
  No release PR auto-merge, scheduled tag publication, tag movement or
  PyPI-gate bypass. See [release process](docs/release_process.md#release-cadence).

### Flow

```
feat:/fix: PR merged into main
        |
  Release Please  ->  Release PR (version + CHANGELOG)
        |  maintainer reviews and merges
  tag vX.Y.Z + GitHub Release
        |
  publish.yml  (started by the tag)
        build -> lib-tests -> wheel-tests
              -> azure-e2e -> PyPI
```

1. Merge Conventional-Commit PRs into `main`. Release Please keeps an open **Release PR** showing exactly what the next release would be.
2. Merging that Release PR is the act of cutting a release.
3. Release Please tags the release commit and publishes the GitHub Release. The tag starts `publish.yml`.
4. Every verification tier runs in that one workflow. PyPI upload happens only if all of them pass.

**Certification is an in-chain gate.** `azure-e2e` deploys to real Azure and runs the live e2e suite at the same ref being published, so it covers the exact published commit by construction. There is no separate certification step to dispatch, and no cross-run SHA or freshness matching to get wrong.

**`RELEASE_PLEASE_TOKEN` is load-bearing.** It is a fine-grained PAT stored as a repository secret. The default `GITHUB_TOKEN` cannot trigger other workflows, which would leave the Release PR without the required status checks — permanently unmergeable — and would stop the tag from starting `publish.yml`. The PAT grants repository write only; PyPI upload uses OIDC Trusted Publishing and cannot be reached with it. **Fine-grained PATs expire**: when it does, no Release PR appears. Regenerate it and update the secret before the expiry date.

### Tiered runtime verification (what gates a release)

Every tier runs inside `publish.yml` on the tag, and **all of them gate the upload**:

| Tier | Catches |
| --- | --- |
| `build` | tag/`__version__` mismatch; produces the one artifact that is later uploaded |
| `lib-tests` | library unit regressions against the **source tree** — this is where the ≥95% coverage gate is enforced |
| `wheel-tests` | packaging regressions — runs the **same unit suite (including the `examples/` smoke tests) against the *installed built wheel*** (imports resolve from site-packages, not `src/`), so missing wheel files, bad metadata, or install-only import errors fail fast. This is how the examples are exercised against a built wheel, not just the source tree. Coverage is not re-measured here. |
| `azure-e2e` | cloud-only drift — deploys this package's own `examples/e2e_app/` to real Azure (Y1 Consumption), runs the native LangGraph HTTP e2e (health/invoke/stream), and uploads an `azure-cert` record keyed by commit SHA + version. |
| `publish` | uploads the exact artifact `build` produced; it never rebuilds |

Unlike the sibling repos, this package has **no** cookbook host-smoke tier. The real-Azure e2e deploys this package's own example app and exercises the native LangGraph routes, so it *is* the package-native runtime proof. Critically, the certification builds the candidate **wheel from the release ref** and bundles it into the example app (`examples/e2e_app/wheels/`), so Azure certifies the release commit's source — not the last-published PyPI build.

### Recovery
- **Any gate failed.** Nothing was uploaded, so the version is still free. Fix the cause and re-run the workflow on the same tag (`gh workflow run publish.yml --ref vX.Y.Z`), or fix forward on `main` and let the next Release PR cut a new version. Never move or reuse a tag.
- **A tag exists but was never published.** A valid resting state. Re-run publish, or abandon the version and let the next release take the following number.
- **Release PR stopped appearing.** First check that `RELEASE_PLEASE_TOKEN` has not expired. Then check for a stale `autorelease: pending` label on an already-merged Release PR — Release Please treats that as a release still in flight and will not open another. This failure is silent: the workflow still reports success.
- **Break-glass (automation unavailable).** Bump `__version__`, match `.release-please-manifest.json`, commit, tag, and push. The tag starts the same gated workflow — never bypass it.

## Golden Commands

Use Makefile entry points only. Do not bypass the Makefile in CI or contributor guidance.
Security entry points and verified candidate-inventory rules are documented in
[SECURITY.md](SECURITY.md#automated-security-controls). `make security` includes
the expanded executable-surface inventory used by CI.

| Purpose | Command |
| --- | --- |
| Environment setup | `make install` |
| Format code | `make format` |
| Check formatting (`src`, `tests`) | `make format-check` |
| Lint | `make lint` |
| Type check | `make typecheck` |
| Tests | `make test` |
| Coverage | `make cov` |
| Full validation | `make check-all` |
| Docs build | `make docs` |
| Package build | `make build` |

## Commit Rules

Titles for issues, pull requests, and commits follow the **Title Convention** in [`CONTRIBUTING.md`](CONTRIBUTING.md#title-convention), the single source of truth for the format and the allowed types.

## Pull Request Writing

- Make the title identify the concrete component and change in plain English; do not use unexplained internal risk codes or tier labels, review-round counters, phase IDs, or vague process jargon. Retain established technical terms and the Conventional Commit type, scope, and breaking-change marker.
- Make the description understandable without reading prior agent sessions or linked issues. Describe the actual risk and affected behavior in words, separate published changes from planned or local-only work, and preserve required review evidence and explicit maintainer authorization.
- When creating, updating, or reviewing a PR, check the title and description for these points and correct unclear wording before merge. Do not change release-generated or dependency-bot titles solely for style.

Write PR titles and descriptions for maintainers and contributors rather than for an internal review agent. Follow the title convention in `CONTRIBUTING.md`.

- Describe what changed and why under concise `Summary`, `Changes`, `Validation`, and `Related Issues` sections, preserving project-specific verification and compatibility notes.
- Record checks actually run with results. Distinguish pending GitHub CI from completed local validation; do not imply unrun commands passed.
- Retain significant findings, migration risks, and stacked PR dependencies; omit routine agent transcripts, review-round counters, empty SHA/risk fields, and redundant policy commentary.
- Apply these rules across Codex, Claude, OpenCode, Copilot, and human contributions. Check the saved PR title and body after editing.
- See `docs/review-evidence-policy.md` for security, release and other high-risk review requirements. Do not weaken required CI or maintainer decisions.

### Readable checklist references

In PR/issue titles, bodies and comments, commit messages, docs and code comments,
describe checklist items, acceptance items, work items and rows in plain words,
not by number or unexplained code. Link the issue only for context. Define any
necessary code at first use; real code/test identifiers may remain unchanged.
`tests/test_readable_references.py` guards tracked text in the existing unit lanes.

## Agent Rules

Security changes must follow [SECURITY.md](SECURITY.md), including exact scan
scope, redacted evidence, expiring exceptions and documented authorization gaps.

When using AI-assisted development:

- Prefer small, reviewable changes.
- Do not guess about behavior that can be verified.
- Follow this repository's established structure, scope, and contribution rules.
- Update docs, examples, and tests together when behavior changes.

## Final Rule

Prefer the smallest change that improves existing LangGraph users' experience or protects a real supported contract. Do not add a management tool, policy test or document merely because a rule can be automated or documented.

## Merge Policy

- `main` requires a pull request, every required status check green, and all conversations resolved. It requires **zero approving reviews**: `yeongseon` is the only account with push access and GitHub forbids approving your own PR, so a required approval could only ever be met by an administrator bypass. The required checks are what guard `main`.
- **Never use `gh pr merge --admin` to skip a failing or pending required check.**
- Review is still expected, just not enforced. An AI review (`COMMENTED`) is not an approval.
- **Dependabot:** `pip` patch/minor updates auto-merge on green CI. `github-actions` updates never auto-merge — confirm each pinned SHA matches its claimed tag (`git ls-remote --tags <repo>`, compare against the dereferenced `^{}` commit) before merging. `dependabot-automerge.yml` enforces the split. A `pip` update auto-merges only when it changes `pyproject.toml` alone and leaves the published requirements unchanged (runtime dependencies, extras other than `dev`/`docs`, `requires-python`, build requirements); anything else is merged by a maintainer.
- If a second maintainer ever gets push access, raise the approval count back to 1.

## Branch Hygiene

- Merged PR branches are deleted automatically ("Automatically delete head branches" is enabled on this repository); keep that setting on.
- When merging from the CLI, always pass `--delete-branch` (e.g. `gh pr merge --squash --delete-branch`) so the head branch is removed.
- Never delete `main` or `gh-pages`, and never delete a branch that still has an open PR.
- Run `git fetch -p` periodically to prune stale local tracking refs.
