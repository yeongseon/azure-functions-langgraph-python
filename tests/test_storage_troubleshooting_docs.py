"""Storage troubleshooting row quotes what the native route answers with (#926)."""

from __future__ import annotations

from pathlib import Path
import re

from azure_functions_langgraph import _execution_plan

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
TROUBLESHOOTING = DOCS / "troubleshooting.md"
HEADING = "## Storage and persistence settings"


def _section() -> str:
    text = TROUBLESHOOTING.read_text()
    start = text.index(HEADING)
    nxt = re.search(r"^## ", text[start + len(HEADING) :], re.MULTILINE)
    end = start + len(HEADING) + nxt.start() if nxt else len(text)
    return text[start:end]


def _row(label: str) -> str:
    return next(line for line in _section().splitlines() if line.startswith(f"| {label} |"))


def test_missing_container_row_quotes_what_the_native_route_answers_with() -> None:
    # Given: the missing-container row and the detail the handlers return when the lock fails
    row = _row("Missing container")

    # When/Then: the row quotes that text from the code, the correlation header and the old symptom
    assert f"`{_execution_plan.LOCK_ACQUIRE_FAILED_DETAIL}`" in row
    assert "`Graph execution failed`" in row
    assert "`X-Request-ID`" in row
    assert "empty body (0.13.0)" in row


def test_postgres_setting_name_is_consistent() -> None:
    # Given: docs, examples and the root README
    files = [
        *DOCS.rglob("*.md"),
        *(ROOT / "examples").rglob("*.md"),
        *(ROOT / "examples").rglob("*.py"),
        ROOT / "README.md",
    ]

    # When: searching for the old standalone name
    stale = [
        str(f.relative_to(ROOT))
        for f in files
        if re.search(r"(?<![A-Z_])POSTGRES_CONN_STRING(?![A-Z_])", f.read_text())
    ]

    # Then: it appears nowhere
    assert stale == []
    assert "LANGGRAPH_POSTGRES_CONNECTION_STRING" in (DOCS / "production-guide.md").read_text()
