from __future__ import annotations

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = ROOT / "examples"
INVENTORY_DOC = ROOT / "docs" / "examples-inventory.md"

VALID_DECISIONS = frozenset(
    {"keep", "candidate-replace-by-upstream", "merge", "move-to-tests", "remove"}
)


def _get_actual_example_directories() -> set[str]:
    return {
        path.name
        for path in EXAMPLES_DIR.iterdir()
        if path.is_dir() and not path.name.startswith((".", "_")) and path.name != "wheels"
    }


def _parse_inventory_sections(text: str) -> dict[str, str]:
    detailed_part = text.split("## Detailed Directory Inventory", 1)[1]
    raw_sections = re.split(r"\n### ([a-z0-9_]+)\n", detailed_part)
    entries: dict[str, str] = {}
    duplicates: list[str] = []

    for i in range(1, len(raw_sections), 2):
        name = raw_sections[i].strip()
        body = raw_sections[i + 1]
        if name in entries:
            duplicates.append(name)
        entries[name] = body

    assert not duplicates, f"Duplicate inventory entries found: {duplicates}"
    return entries


def test_every_example_directory_has_inventory_entry() -> None:
    # Given: the real examples directories in the repository
    actual_dirs = _get_actual_example_directories()
    inventory_text = INVENTORY_DOC.read_text(encoding="utf-8")

    # When: the detailed inventory sections are parsed
    cataloged_entries = _parse_inventory_sections(inventory_text)
    cataloged_dirs = set(cataloged_entries.keys())

    # Then: the catalog matches the directories exactly without missing or stale items
    missing = actual_dirs - cataloged_dirs
    stale = cataloged_dirs - actual_dirs
    assert not missing, f"Missing examples in docs/examples-inventory.md: {sorted(missing)}"
    assert not stale, f"Stale entries in docs/examples-inventory.md: {sorted(stale)}"


def test_inventory_entries_have_required_fields_and_valid_decisions() -> None:
    # Given: the parsed inventory entries from docs/examples-inventory.md
    inventory_text = INVENTORY_DOC.read_text(encoding="utf-8")
    cataloged_entries = _parse_inventory_sections(inventory_text)

    # When: each entry is validated for required metadata
    for name, body in cataloged_entries.items():
        assert f"- **Directory**: `examples/{name}`" in body, f"{name}: missing directory line"
        assert "- **Unique Learning Purpose**:" in body, f"{name}: missing purpose"
        assert "- **References**:" in body, f"{name}: missing references"
        assert "- **External Links**:" in body, f"{name}: missing external links"
        assert "- **Verification Tier**:" in body, f"{name}: missing verification tier"
        assert "- **Open PRs and Contributor Claims**:" in body, f"{name}: missing claims"
        assert "- **Decision**:" in body, f"{name}: missing decision"
        assert "- **Reason**:" in body, f"{name}: missing reason"

        decision_match = re.search(r"- \*\*Decision\*\*:\s*([a-z-]+)\.", body)
        assert decision_match is not None, f"{name}: could not parse decision"
        decision = decision_match.group(1)
        assert decision in VALID_DECISIONS, f"{name}: invalid decision {decision}"

        # Then: candidates for replacement or move require concrete evidence conditions
        if decision in {"candidate-replace-by-upstream", "merge", "move-to-tests"}:
            has_evidence_field = (
                "- **Evidence Required Before Deletion**:" in body
                or "- **Evidence Required Before Deletion or Move**:" in body
            )
            assert has_evidence_field, f"{name}: missing required deletion evidence section"


def test_inventory_summary_table_covers_all_directories() -> None:
    # Given: the real example directories and the markdown inventory
    actual_dirs = _get_actual_example_directories()
    inventory_text = INVENTORY_DOC.read_text(encoding="utf-8")

    summary_part = inventory_text.split("## Decisions Summary", 1)[1].split(
        "## Detailed Directory Inventory", 1
    )[0]

    # When: summary table rows are parsed
    table_rows = re.findall(r"^\|\s*`([a-z0-9_]+)`\s*\|\s*([a-z-]+)\s*\|", summary_part, re.M)
    table_dirs = {row[0] for row in table_rows}

    # Then: every example directory has a row in the summary table
    missing = actual_dirs - table_dirs
    stale = table_dirs - actual_dirs
    assert not missing, f"Missing examples in summary table: {sorted(missing)}"
    assert not stale, f"Stale entries in summary table: {sorted(stale)}"
