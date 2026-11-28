from __future__ import annotations

from fnmatch import fnmatchcase
from pathlib import Path
import re
import subprocess
from typing import Final

import pytest

ROOT: Final = Path(__file__).resolve().parents[1]
EXCLUDED: Final = {
    "CHANGELOG.md": "Release Please owns historical release text.",
    "docs/changelog.md": "Published changelog mirrors release-owned history.",
    "docs/api-inventory.*": "Generated API inventories retain machine identifiers.",
    "docs/evidence/**": "Raw captures must retain their original evidence.",
    "tests/fixtures/**": "Fixtures preserve exact inputs and historical formats.",
    "tests/test_readable_references.py": "Detector inputs deliberately include rejected notation.",
}
ALLOWED_TOKENS: Final = frozenset({"B1", "S1", "P1V2", "Y1", "FC1", "F1", "P50", "P95", "P99"})
LINE_EXCEPTIONS: Final = {
    (
        "AGENTS.md",
        "Never write P0/P1/P2.",
    ): "Existing prohibition names disallowed priority syntax.",
    (
        "CONTRIBUTING.md",
        'Bad: "acceptance item 3"; good: "identical upserts change the ETag"',
    ): "Contributor guidance explicitly contrasts rejected and readable references.",
}
# Word boundaries exclude identifiers/hashes; percent prefixes exclude encoded bytes.
REFERENCE: Final = re.compile(
    r"(?<![\w%])(?:"
    r"(?i:(?:#\d+\s+)?(?:(?:acceptance|checklist|work)[ -]+)?items?[ \t]+#?\d+\b)"
    r"|(?i:(?:#\d+\s+|(?:acceptance|checklist|work)[ -]+)rows?[ \t]+#?\d+\b)"
    r"|(?i:[A-Z]\d{1,2}(?:[ \t]*/[ \t]*[A-Z]?\d{1,2})+\b)"
    r"|[UWA]\d{1,2}(?:[ \t]*[–-][ \t]*[UWA]?\d{1,2})?\b"
    r")",
)


def unreadable_references(text: str, path: str) -> list[str]:
    findings: list[str] = []
    for match in REFERENCE.finditer(text):
        notation = match.group()
        tokens = re.split(r"\s*/\s*", notation)
        if all(token.upper() in ALLOWED_TOKENS for token in tokens):
            continue
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        line = text[line_start : line_end if line_end >= 0 else len(text)]
        if any(
            path == allowed_path and fragment in line and notation in fragment
            for allowed_path, fragment in LINE_EXCEPTIONS
        ):
            continue
        number = text.count("\n", 0, match.start()) + 1
        findings.append(f"{path}:{number}: {notation}")
    return findings


def test_tracked_text_uses_readable_references() -> None:
    # Given tracked repository contents, including unstaged edits.
    tracked = (
        subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=5,
        )
        .stdout.decode()
        .split("\0")
    )
    # When scanning text while preserving explicitly excluded evidence and fixtures.
    findings: list[str] = []
    for name in filter(None, tracked):
        path = ROOT / name
        if any(fnmatchcase(name, pattern) for pattern in EXCLUDED):
            continue
        if not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        findings.extend(unreadable_references(text, name))
    # Then failures identify the file/line and the required correction.
    assert not findings, (
        "Write what the item is, not its number; see AGENTS.md. "
        "Replace unexplained codes with plain words; define real identifiers at first use.\n"
        + "\n".join(findings)
    )


@pytest.mark.parametrize(
    "text",
    [
        "#801 item 1",
        "#994 acceptance item 3",
        "acceptance item 3",
        "checklist items 2–4",
        "work-item 2",
        "item 3",
        "#801 row 2",
        "checklist row 2",
        "U1/U2/U3/U5",
        "W1–W3",
        "A1/A7",
        "U2",
        "W12",
        "acceptance item 3\n",
    ],
)
def test_detector_rejects_opaque_references(text: str) -> None:
    # Given a reference whose meaning requires an external checklist.
    # When detecting its notation.
    findings = unreadable_references(text, "docs/example.md")
    # Then it is rejected with a source location.
    assert findings and findings[0].startswith("docs/example.md:1:")


@pytest.mark.parametrize(
    "text",
    [
        "B1 / S1 / P1v2 / Y1 / FC1 / F1",
        "P50/P95/P99",
        "p50 / p95",
        "user%2F42%20%C3%A9",
        "a1b2c3d4",
        "0.14.2",
        "priority: medium",
        "Step 5",
        "Python 3.11",
        "test_u1_an_identical_upsert",
        'user_id = "u1"',
        "14 rows and 2 requests",
        "#801 write-cost decision",
    ],
)
def test_detector_accepts_legitimate_notation(text: str) -> None:
    # Given a platform notation, identifier or descriptive reference.
    # When detecting opaque references.
    findings = unreadable_references(text, "docs/example.md")
    # Then the legitimate notation is preserved.
    assert findings == []
