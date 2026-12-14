from datetime import date
import json
from pathlib import Path

import pytest

from tools.runtime_audit import classify_audit
from tools.security_evidence import classify_bandit, semgrep_evidence
from tools.security_report import Status, write_report


@pytest.mark.parametrize("raw", ["", "{}", "{", '{"dependencies": []}'])
def test_unusable_audit_is_not_clean_or_a_vulnerability(raw: str) -> None:
    # Given: absent, malformed or empty scanner evidence.
    # When: a nominally successful tool result is classified.
    result = classify_audit(raw, 0)
    # Then: the release fails distinctly from an advisory finding.
    assert result.status in {Status.TOOL_ERROR, Status.INCOMPLETE}
    assert result.returncode in {2, 3}


@pytest.mark.parametrize("code", [2, -9, 127])
def test_scanner_crash_is_tool_error(code: int) -> None:
    # Given: even valid-looking output cannot override a crashed tool.
    raw = json.dumps({"dependencies": [{"name": "pydantic", "version": "2", "vulns": []}]})
    # When: the scanner failed operationally.
    result = classify_audit(raw, code)
    # Then: it fails as tool error, not a vulnerability.
    assert result.status == Status.TOOL_ERROR


@pytest.mark.parametrize("severity", [None, "UNKNOWN", "LOW", "HIGH"])
def test_every_unexcepted_advisory_blocks_even_unknown_severity(severity: str | None) -> None:
    # Given: pip-audit does not reliably supply severity; unknown is never safe.
    raw = json.dumps(
        {
            "dependencies": [
                {
                    "name": "pkg",
                    "version": "1",
                    "vulns": [
                        {
                            "id": "GHSA-abcd-1234-efgh",
                            "severity": severity,
                            "description": "secret-canary",
                        }
                    ],
                }
            ]
        }
    )
    # When: an advisory is reported.
    result = classify_audit(raw, 1)
    # Then: all severities block, and raw diagnostic prose is discarded.
    assert result.status == Status.FAIL
    assert "secret-canary" not in repr(result)


def test_clean_nonempty_audit_passes() -> None:
    # Given: one actually audited package.
    raw = '{"dependencies":[{"name":"pkg","version":"1","vulns":[]}]}'
    # When: scanner output and exit agree.
    result = classify_audit(raw, 0)
    # Then: nonzero scope is recorded.
    assert result.status == Status.PASS
    assert result.counts["packages"] == 1


def test_semgrep_success_is_explicit_action_outcome_only() -> None:
    result = semgrep_evidence("success")
    assert result.status == Status.INCOMPLETE
    assert "action outcome only" in result.message


@pytest.mark.parametrize(
    "raw", ["", "{}", '{"metrics":{"_totals":{"loc":0}},"results":[],"errors":[]}']
)
def test_bandit_missing_or_zero_scope_blocks(raw: str) -> None:
    # Given: a scanner that analyzed no relevant product files.
    # When: its result is classified.
    result = classify_bandit(raw, 0)
    # Then: missing evidence is not a clean pass.
    assert result.status in {Status.TOOL_ERROR, Status.INCOMPLETE}


def test_bandit_evidence_drops_source_and_error_text(tmp_path: Path) -> None:
    # Given: raw source and diagnostics may carry credentials.
    raw = json.dumps(
        {
            "metrics": {"src/a.py": {"loc": 1}, "_totals": {"loc": 1}},
            "errors": [],
            "results": [
                {
                    "test_id": "B105",
                    "filename": "src/a.py",
                    "line_number": 1,
                    "issue_severity": "LOW",
                    "issue_confidence": "HIGH",
                    "code": "secret-canary",
                    "issue_text": "secret-canary",
                }
            ],
        }
    )
    result = classify_bandit(raw, 1, floor=1)
    # When: allow-listed evidence is persisted.
    code = write_report([result], tmp_path)
    # Then: only structural finding metadata survives.
    assert code == 1
    assert "secret-canary" not in (tmp_path / "summary.json").read_text(encoding="utf-8")
    assert result.findings[0].id == "B105"


@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped", ""])
def test_semgrep_action_failure_or_absence_never_passes(outcome: str) -> None:
    # Given: action-only evidence has no reliable file/finding counts.
    # When: the action does not succeed.
    result = semgrep_evidence(outcome)
    # Then: it remains a distinct non-pass, not an invented clean scan.
    assert result.returncode != 0


def test_expired_static_exception_blocks() -> None:
    from tools.security_exceptions import parse_exceptions

    # Given: a reviewed exception whose deadline has elapsed.
    policy = [
        {
            "id": "B105",
            "file": "src/a.py",
            "source": '["token","=","None"]',
            "occurrence": 1,
            "kind": "reviewed-static",
            "reason": "non-secret",
            "owner": "maintainer",
            "added": "2026-10-01",
            "expires": "2026-10-20",
        }
    ]
    # When / Then: expired review cannot bypass a finding.
    with pytest.raises(ValueError):
        parse_exceptions(json.dumps(policy), date(2026, 10, 23))


@pytest.mark.parametrize(
    "changed",
    [
        'value = call("changed", safe=True)\n',
        'value = call("reviewed", safe=False)\n',
        'value = call(" reviewed", safe=True)\n',
    ],
)
def test_source_identity_changes_when_any_statement_token_changes(changed: str) -> None:
    from tools.security_source import source_inventory

    # Given: the complete reviewed statement, not just the scanner's first line.
    reviewed = source_inventory('value = call(\n    "reviewed",\n    safe=True,\n)\n').at_line(1)
    # When: a literal, argument or literal whitespace changes.
    edited = source_inventory(changed).at_line(1)
    # Then: the approval identity changes.
    assert edited != reviewed


def test_source_identity_preserves_multiline_literal_indentation() -> None:
    from tools.security_source import source_inventory

    # Given: a string literal containing indentation significant to its value.
    reviewed = source_inventory('value = """first\n    second"""\n').at_line(1)
    # When: only literal indentation changes.
    edited = source_inventory('value = """first\nsecond"""\n').at_line(1)
    # Then: normalization must not dedent literal contents.
    assert edited != reviewed


def test_source_identity_counts_unflagged_identical_statements() -> None:
    from tools.security_source import source_inventory

    # Given: identical statements, irrespective of scanner decisions.
    inventory = source_inventory("value = call()\nvalue = call()\n")
    # When: the second occurrence is identified.
    identity = inventory.at_line(2)
    # Then: an approval for the first occurrence cannot match the second.
    assert identity.occurrence == 2
    assert identity != inventory.at_line(1)


def test_source_identity_rejects_ambiguous_same_line_statements() -> None:
    from tools.security_source import source_inventory

    # Given: line-only scanner metadata cannot disambiguate two statements.
    inventory = source_inventory("value = call(); value = call()\n")
    # When / Then: ambiguity fails closed rather than reusing one approval.
    with pytest.raises(ValueError):
        inventory.at_line(1)


def test_source_identity_passes_when_only_layout_changes() -> None:
    from tools.security_source import source_inventory

    # Given: token-equivalent multiline source with a non-ASCII literal.
    reviewed = source_inventory('value = call(\n    "한국어",\n    safe=True,\n)\n').at_line(1)
    # When: layout and a non-suppression comment change, but token text does not.
    formatted = source_inventory('value=call("한국어",safe = True,) # layout\n').at_line(1)
    # Then: the identity is stable without dropping literal bytes.
    assert formatted == reviewed
