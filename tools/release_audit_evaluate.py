"""Pure version-by-version release consistency decisions."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from urllib.parse import quote

from tools.release_audit_gates import covered_gate, gate_errors, select_run
from tools.release_audit_model import (
    AuditError,
    ExceptionEntry,
    Finding,
    Registry,
    Run,
    Snapshot,
    VersionAudit,
    VersionFacts,
    timestamp,
    version_key,
)


def run_expired(dates: list[str], registry: Registry, now: datetime) -> bool:
    """GitHub deletes old workflow runs, so absence stops being evidence after that."""
    limit = timedelta(days=registry.run_retention_days)
    return bool(dates) and all(now - timestamp(date) >= limit for date in dates)


def publication_run_id(facts: VersionFacts, expired: bool) -> int | None:
    """Return the run that published the files; attestations still name an expired one."""
    if facts.run is not None:
        return facts.run.id if facts.run.conclusion == "success" else None
    attested = {a.run_id for f in facts.files for a in f.attestations}
    if expired and len(attested) == 1 and all(f.attestations for f in facts.files):
        return attested.pop()
    return None


def exception_mismatches(run: Run | None, entry: ExceptionEntry) -> list[str]:
    messages: list[str] = []
    if run is None or (run.id, run.conclusion) != (entry.run_id, entry.run_conclusion):
        messages.append("Exception run id/conclusion differs from evidence.")
    expected = tuple((name, "failure") for name in entry.failed_jobs) + tuple(
        (name, "skipped") for name in entry.skipped_jobs
    )
    if run is None or any(
        [j.conclusion for j in run.jobs if j.name == name] != [conclusion]
        for name, conclusion in expected
    ):
        messages.append("Exception failed/skipped jobs differ from evidence.")
    return messages


def audit_version(  # noqa: C901 - one branch per audited fact
    facts: VersionFacts, registry: Registry, now: datetime
) -> VersionAudit:
    facts = replace(facts, run=select_run(facts, registry.gate_policy))
    release, tag, run = facts.release, facts.tag, facts.run
    page = f"https://pypi.org/project/{quote(registry.project, safe='')}/{facts.version}/#files"
    release_url = release.url if release else ""
    run_url = run.html_url if run else ""
    links = tuple(url for url in (release_url, run_url, page) if url)
    findings: list[Finding] = []

    def add(code: str, message: str) -> None:
        findings.append(Finding(code, message, links))

    pending = run is not None and run.status != "completed"
    expired = False
    if run is None:
        dates = ([tag.committed_at] if tag else []) + (
            [release.published_at] if release and release.published_at else []
        )
        expired = run_expired(dates, registry, now)
        pending = any(
            timedelta(0) <= now - timestamp(d) < timedelta(hours=registry.pending_grace_hours)
            for d in dates
        )
    if tag:
        if release is None:
            add("tag-without-release", "Tag has no GitHub Release; inspect release creation.")
        if tag.source_version != facts.version:
            add("tag-version-mismatch", "Source __version__ differs from the tag version.")
        if not tag.ancestor:
            add("tag-not-on-main", "Tag commit is not an ancestor of the recorded main commit.")
    if release and not tag:
        add("release-without-tag", "Published GitHub Release has no tag in the snapshot.")
    if release and release.prerelease:
        add("release-prerelease", "Numeric GitHub Release is marked prerelease.")
    if run is None and not expired:
        add("no-publish-run", "No publish workflow run exists for this tag.")
    elif run is not None:
        if run.status == "completed" and run.conclusion != "success":
            add("publish-run-failed", "Publish workflow did not conclude success.")
        findings.extend(
            replace(error, links=links) for error in gate_errors(facts, registry.gate_policy)
        )
        if tag and run.head_sha != tag.commit:
            add("gate-not-successful", "Publish run head SHA differs from the tag commit.")
    if release and not facts.files:
        add("no-pypi-files", "GitHub Release exists but PyPI has no distribution files.")
    if facts.files:
        if release is None:
            add("pypi-without-release", "PyPI files have no GitHub Release.")
        publish_run_id = publication_run_id(facts, expired)
        if tag is None or pending or publish_run_id is None:
            add(
                "pypi-without-successful-run",
                "PyPI files lack a successful publish run for the tag.",
            )
        if {f.packagetype for f in facts.files} != {"sdist", "bdist_wheel"}:
            add("pypi-incomplete", "PyPI must contain both wheel and source distributions.")
        for file in facts.files:
            if file.yanked:
                add("yanked", f"PyPI file {file.filename} is yanked.")
            if version_key(facts.version) >= version_key(registry.provenance_since):
                if not file.attestations:
                    add("provenance-missing", f"PyPI file {file.filename} has no provenance.")
                if any(
                    (p.workflow, p.environment)
                    not in (
                        (registry.publish_workflow, "production"),
                        ("publish-pypi.yml", "pypi"),  # legacy publisher before the rename
                    )
                    or p.repository not in (registry.repository, *registry.repository_aliases)
                    or p.kind != "GitHub"
                    for p in (*file.publishers, *(a.publisher for a in file.attestations))
                ):
                    add(
                        "provenance-publisher-mismatch",
                        f"Unexpected publisher for {file.filename}.",
                    )
                for attestation in file.attestations:
                    if (attestation.subject_name, attestation.subject_sha256) != (
                        file.filename,
                        file.sha256,
                    ):
                        add(
                            "provenance-subject-mismatch",
                            f"Attestation subject differs from {file.filename}.",
                        )
                    if (
                        attestation.source_repository
                        not in tuple(
                            "https://github.com/" + r
                            for r in (registry.repository, *registry.repository_aliases)
                        )
                        or tag is None
                        or attestation.source_digest != tag.commit
                        or attestation.source_ref != "refs/tags/" + tag.name
                        or attestation.run_id != (run.id if run else publish_run_id)
                    ):
                        add(
                            "provenance-source-mismatch",
                            f"Attestation source/run differs for {file.filename}.",
                        )
    entry = next((e for e in registry.exceptions if e.tag == "v" + facts.version), None)
    if entry:
        if tag is None:
            add("exception-unknown-tag", "Registered exception tag is absent from the snapshot.")
        if facts.files:
            add("exception-stale", "Registered unpublished candidate now has PyPI files.")
        if not expired:
            for message in exception_mismatches(run, entry):
                add("exception-evidence-mismatch", message)
        allowed = {"no-pypi-files", "publish-run-failed"}
        if entry.reason == "tag-version-gate":
            allowed.add("tag-version-mismatch")
        findings = [
            replace(f, covered=True) if f.code in allowed or covered_gate(f, entry) else f
            for f in findings
        ]
    uncovered = [f for f in findings if not f.covered]
    waiting = {"no-publish-run", "no-pypi-files"}
    if uncovered and not (
        pending and not facts.files and all(f.code in waiting for f in uncovered)
    ):
        verdict = "DEFECT"
    elif pending:
        verdict = "PENDING"
    else:
        verdict = "EXCEPTED" if entry else "PUBLISHED"
    return VersionAudit(
        facts.version,
        release_url,
        tuple(page for _ in facts.files),
        run_url,
        (run.conclusion or run.status) if run else ("expired" if expired else "absent"),
        verdict,
        tuple(findings),
        tuple(
            f"Later run {r.id} ({r.event}): {r.conclusion or r.status} {r.html_url}"
            for r in facts.runs
            if run and r.id > run.id
        ),
    )


def evaluate(snapshot: Snapshot, registry: Registry, now: datetime) -> list[VersionAudit]:
    if (snapshot.repository, snapshot.project) != (registry.repository, registry.project):
        raise AuditError("snapshot repository/project differs from registry")
    recorded = {v.version: v for v in snapshot.versions}
    for registered in registry.exceptions:
        recorded.setdefault(
            registered.tag[1:], VersionFacts(registered.tag[1:], None, None, None, ())
        )
    audits = [audit_version(recorded[v], registry, now) for v in sorted(recorded, key=version_key)]
    result: list[VersionAudit] = []
    for audit in audits:
        entry = next((e for e in registry.exceptions if e.tag == "v" + audit.version), None)
        if entry and (entry.successor not in recorded or not recorded[entry.successor].files):
            audit = replace(
                audit,
                verdict="DEFECT",
                findings=(
                    *audit.findings,
                    Finding(
                        "exception-evidence-mismatch",
                        "Recorded successor has no PyPI files in snapshot.",
                        (
                            f"https://pypi.org/project/{quote(registry.project, safe='')}/"
                            f"{entry.successor}/",
                        ),
                    ),
                ),
            )
        result.append(audit)
    return result
