from dataclasses import asdict
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from tools.security_evidence import run_bandit
from tools.security_report import Status
from tools.security_source import source_inventory


@pytest.mark.parametrize("scope", ["src", "examples", "scripts", "tools", "tests/host_smoke"])
@pytest.mark.parametrize("missing", [False, True])
def test_each_required_surface_must_contain_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str, missing: bool
) -> None:
    # Given: aggregate inventory exceeds the floor but one required surface is empty or absent.
    monkeypatch.chdir(tmp_path)
    metrics = {}
    for surface in ("src", "examples", "scripts", "tools", "tests/host_smoke"):
        directory = tmp_path / surface
        if surface == scope and missing:
            continue
        directory.mkdir(parents=True)
        if surface != scope:
            for index in range(26):
                path = directory / f"module{index}.py"
                path.write_text("value = 1\n")
                metrics[path.relative_to(tmp_path).as_posix()] = {"loc": 1}
    (tmp_path / "security").mkdir()
    (tmp_path / "security/bandit-policy.json").write_text(
        '{"exceptions": [], "inline_suppressions": []}'
    )
    raw = json.dumps({"metrics": {**metrics, "_totals": {"loc": 104}}, "errors": [], "results": []})
    # When: the scanner reports exactly the nonempty on-disk files.
    with patch(
        "tools.security_evidence.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, raw),
    ):
        result = run_bandit()
    # Then: aggregate coverage cannot hide a missing execution surface.
    assert result.status == Status.INCOMPLETE


def test_exception_processing_preserves_incomplete_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given: every surface exists but the scan falls below the file floor.
    monkeypatch.chdir(tmp_path)
    metrics = {}
    for surface in ("src", "examples", "scripts", "tools", "tests/host_smoke"):
        directory = tmp_path / surface
        directory.mkdir(parents=True)
        (directory / "one.py").write_text("value = 1\n")
        metrics[f"{surface}/one.py"] = {"loc": 1}
    (tmp_path / "security").mkdir()
    (tmp_path / "security/bandit-policy.json").write_text(
        '{"exceptions": [], "inline_suppressions": []}'
    )
    raw = json.dumps({"metrics": {**metrics, "_totals": {"loc": 5}}, "errors": [], "results": []})
    # When: an otherwise clean scan enters the exception processor.
    with patch(
        "tools.security_evidence.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, raw),
    ):
        result = run_bandit()
    # Then: no policy can convert incomplete scope into PASS.
    assert result.status == Status.INCOMPLETE


@pytest.fixture
def reviewed_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for surface in ("src", "examples", "scripts", "tools", "tests/host_smoke"):
        directory = tmp_path / surface
        directory.mkdir(parents=True)
        for index in range(20):
            (directory / f"module{index}.py").write_text("value = 1\n")
    path = tmp_path / "src/reviewed.py"
    path.write_text('password = "reviewed"\n')
    (tmp_path / "security").mkdir()
    return path


def approve(path: Path, *, inline: bool = False) -> None:
    inventory = source_inventory(path.read_text(encoding="utf-8"))
    today = date.today()
    entry = {
        "id": "B105",
        "file": "src/reviewed.py",
        **asdict(inventory.at_line(1)),
        "kind": "reviewed-static",
        "reason": "test fixture, not a credential",
        "owner": "maintainer",
        "added": today.isoformat(),
        "expires": (today + timedelta(days=30)).isoformat(),
    }
    if inline:
        entry["comment"] = inventory.suppressions[0][0]
    Path("security/bandit-policy.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "exceptions": [] if inline else [entry],
                "inline_suppressions": [entry] if inline else [],
            }
        )
    )


def collect(lines: tuple[int, ...]) -> Status:
    metrics = {
        path.as_posix(): {"loc": 1}
        for surface in ("src", "examples", "scripts", "tools", "tests/host_smoke")
        for path in Path(surface).rglob("*.py")
    }
    raw = json.dumps(
        {
            "metrics": {**metrics, "_totals": {"loc": len(metrics)}},
            "errors": [],
            "results": [
                {
                    "test_id": "B105",
                    "filename": "src/reviewed.py",
                    "line_number": line,
                    "issue_severity": "LOW",
                    "issue_confidence": "HIGH",
                }
                for line in lines
            ],
        }
    )
    # Bandit's own output is replaced above, so its installed version is fixed here too:
    # the lane that runs only minimum dependencies does not install Bandit.
    with (
        patch(
            "tools.security_evidence.subprocess.run",
            return_value=subprocess.CompletedProcess([], int(bool(lines)), raw),
        ),
        patch("tools.security_evidence.version", return_value="0.0.0"),
    ):
        return run_bandit().status


@pytest.mark.parametrize("inline", [False, True])
def test_review_passes_when_lines_shift(reviewed_scan: Path, inline: bool) -> None:
    # Given: an exact reviewed statement, optionally with an inventoried suppression.
    source = 'password = "reviewed"' + ("  # nosec B105" if inline else "") + "\n"
    reviewed_scan.write_text(source)
    approve(reviewed_scan, inline=inline)
    reviewed_scan.write_text("# unrelated layout\n\nvalue = 1\n" + source)
    # When: the same finding moves down without any policy change.
    result = collect((4,))
    # Then: line numbers are diagnostic only.
    assert result == Status.PASS


@pytest.mark.parametrize("inline", [False, True])
def test_review_blocks_when_statement_changes(reviewed_scan: Path, inline: bool) -> None:
    # Given: approval does not authorize edits to a literal or expression.
    source = 'password = "reviewed"' + ("  # nosec B105" if inline else "") + "\n"
    reviewed_scan.write_text(source)
    approve(reviewed_scan, inline=inline)
    reviewed_scan.write_text(source.replace('"reviewed"', '"changed"'))
    # When: the scanner reports the changed statement at the same line.
    result = collect((1,))
    # Then: neither static nor inline approval transfers to changed code.
    assert result == Status.INCOMPLETE


def test_review_blocks_when_identical_finding_is_added(reviewed_scan: Path) -> None:
    # Given: only the first occurrence is approved.
    approve(reviewed_scan)
    reviewed_scan.write_text(reviewed_scan.read_text(encoding="utf-8") * 2)
    # When: a second identical statement introduces another finding.
    result = collect((1, 2))
    # Then: the first approval is not a blanket approval for identical code.
    assert result == Status.FAIL


def test_review_blocks_when_new_finding_is_added(reviewed_scan: Path) -> None:
    # Given: one reviewed finding and a different unreviewed finding.
    approve(reviewed_scan)
    reviewed_scan.write_text(reviewed_scan.read_text(encoding="utf-8") + 'password = "new"\n')
    # When: both findings are reported.
    result = collect((1, 2))
    # Then: the unreviewed finding blocks the gate.
    assert result == Status.FAIL


@pytest.mark.parametrize("change", ["removed", "added", "edited", "duplicate", "blanket"])
def test_review_blocks_when_inline_inventory_changes(reviewed_scan: Path, change: str) -> None:
    # Given: an approved inline suppression bound to its exact comment and statement.
    source = 'password = "reviewed"  # nosec B105\n'
    reviewed_scan.write_text(source)
    approve(reviewed_scan, inline=True)
    changed = {
        "removed": source.replace("  # nosec B105", ""),
        "added": source + 'token = "other"  # nosec B105\n',
        "edited": source.replace("B105", "B105 B106"),
        "duplicate": source + source,
        "blanket": source.replace(" B105", ""),
    }
    reviewed_scan.write_text(changed[change])
    # When: the scanner still reports the originally approved finding.
    result = collect((1,))
    # Then: inline inventory mismatch cannot be masked by a static approval.
    assert result == Status.INCOMPLETE


@pytest.mark.parametrize("inline", [False, True])
def test_review_blocks_when_expired(reviewed_scan: Path, inline: bool) -> None:
    # Given: a previously valid review whose expiry is today.
    reviewed_scan.write_text('password = "reviewed"' + ("  # nosec B105" if inline else "") + "\n")
    approve(reviewed_scan, inline=inline)
    path = Path("security/bandit-policy.json")
    policy = json.loads(path.read_text(encoding="utf-8"))
    group = "inline_suppressions" if inline else "exceptions"
    policy[group][0]["expires"] = date.today().isoformat()
    path.write_text(json.dumps(policy))
    # When: a finding attempts to use the expired review.
    result = collect((1,))
    # Then: invalid policy is a tool error, never PASS.
    assert result == Status.TOOL_ERROR


@pytest.mark.parametrize("field", ["reason", "owner", "expires", "added", "source", "occurrence"])
def test_review_blocks_when_mandatory_field_missing(reviewed_scan: Path, field: str) -> None:
    # Given: a policy missing mandatory review metadata or an exact source selector.
    approve(reviewed_scan)
    path = Path("security/bandit-policy.json")
    policy = json.loads(path.read_text(encoding="utf-8"))
    del policy["exceptions"][0][field]
    path.write_text(json.dumps(policy))
    # When: the otherwise matching finding is evaluated.
    result = collect((1,))
    # Then: missing review information cannot approve a finding.
    assert result == Status.TOOL_ERROR
