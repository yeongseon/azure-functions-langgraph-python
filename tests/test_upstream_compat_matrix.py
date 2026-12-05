from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
MATRIX_DOC = ROOT / "docs/upstream-compatibility.md"
README = ROOT / "README.md"
MKDOCS = ROOT / "mkdocs.yml"


def _load_manifest_module() -> ModuleType:
    module_path = ROOT / "tools/official_example_manifest.py"
    spec = importlib.util.spec_from_file_location("official_example_manifest", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("manifest validator unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_matrix_doc_exists_and_linked_in_nav_and_readme() -> None:
    assert MATRIX_DOC.is_file()
    assert "upstream-compatibility.md" in MKDOCS.read_text(encoding="utf-8")
    assert "docs/upstream-compatibility.md" in README.read_text(encoding="utf-8")


def test_matrix_doc_has_no_em_or_en_dashes() -> None:
    content = MATRIX_DOC.read_text(encoding="utf-8")
    assert "\u2014" not in content
    assert "\u2013" not in content


def test_matrix_doc_states_scope_limitation() -> None:
    content = MATRIX_DOC.read_text(encoding="utf-8")
    assert "Non-selected upstream examples are not certified." in content


@pytest.mark.parametrize(
    ("collection", "heading"),
    [("cases", "Representative Scenario Matrix"), ("adoption_cases", "Adoption Scenario Matrix")],
)
def test_matrix_doc_sync_with_manifest_cases(collection: str, heading: str) -> None:
    manifest_mod = _load_manifest_module()
    manifest = manifest_mod.load_manifest(ROOT / "examples/official_langgraph_cases.json")
    content = MATRIX_DOC.read_text(encoding="utf-8")

    cases = getattr(manifest, collection)
    manifest_ids = [c.id for c in cases]
    azure_verified_manifest_ids = {c.id for c in manifest.cases if c.status == "Azure verified"}

    section_match = re.search(
        rf"## {heading}\s*\n\n(.*?)(?=\n## |\Z)",
        content,
        re.DOTALL,
    )
    assert section_match is not None, "Scenario matrix section not found"
    section_text = section_match.group(1)

    raw_table_rows = [
        line.strip()
        for line in section_text.splitlines()
        if "|" in line and "---" not in line and "Scenario / API" not in line
    ]
    parsed_rows = []
    for line in raw_table_rows:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        case_id = cells[0].strip().replace("`", "")
        parsed_rows.append((case_id, cells))

    table_ids = [r[0] for r in parsed_rows]
    assert table_ids == manifest_ids, (
        f"Table scenario IDs {table_ids} do not match manifest IDs {manifest_ids}"
    )

    for case, (_, cells) in zip(cases, parsed_rows, strict=True):
        status_cell = cells[3]
        assert status_cell == case.status, (
            f"Status mismatch for {case.id}: table={status_cell!r}, manifest={case.status!r}"
        )
        if status_cell == "Azure verified":
            assert case.id in azure_verified_manifest_ids

        source_cell = cells[1]
        assert case.source.revision[:7] in source_cell
        assert f"(`{case.id}`)" in content
        assert case.source.revision in content

        manifest_urls = [str(u) for u in case.source.urls]
        cell_urls = [url for _, url in re.findall(r"(?<!\\)\[([^\]]+)\]\(([^)]+)\)", source_cell)]
        assert cell_urls, f"No source URLs found in table row for {case.id}"
        for url in cell_urls:
            assert url in manifest_urls, f"Unexpected source URL in table row for {case.id}: {url}"
        assert manifest_urls[0] in cell_urls, (
            f"Expected primary source URL {manifest_urls[0]} in table row for {case.id}"
        )
        if case.id == "streaming-updates":
            for url in manifest_urls:
                assert url in cell_urls, f"Expected markdown link {url} in table row for {case.id}"
            evidence_urls = [
                url for _, url in re.findall(r"(?<!\\)\[([^\]]+)\]\(([^)]+)\)", cells[4])
            ]
            assert case.evidence[0].removeprefix("docs/") in evidence_urls

        section_pattern = rf"### [^\n]*\(`{re.escape(case.id)}`\)(.*?)(?=\n### |\n## |\Z)"
        detail_match = re.search(section_pattern, content, re.DOTALL)
        assert detail_match is not None, f"Detailed section for {case.id} not found"
        detail_text = detail_match.group(1)

        assert f"revision `{case.source.revision}`" in detail_text, (
            f"Expected revision `{case.source.revision}` in detailed section for {case.id}"
        )
        status_line_match = re.search(r"- \*\*Status on main\*\*:\s*([^\n]+)", detail_text)
        assert status_line_match is not None, f"Status on main line not found for {case.id}"
        status_line = status_line_match.group(1)
        assert f"**{case.status}**" in status_line, (
            f"Expected status '**{case.status}**' in detail for {case.id}, got {status_line!r}"
        )
        if case.status != "Azure verified":
            assert "Azure verified" not in status_line, (
                f"Unexpected 'Azure verified' status in detailed section for {case.id}"
            )

        source_line_match = re.search(r"- \*\*Upstream source\*\*:[^\n]+", detail_text)
        assert source_line_match is not None, f"Upstream source line not found for {case.id}"
        detail_urls = [
            url
            for _, url in re.findall(r"(?<!\\)\[([^\]]+)\]\(([^)]+)\)", source_line_match.group(0))
        ]
        assert detail_urls, f"No URLs found in upstream source line for {case.id}"
        for url in detail_urls:
            assert url in manifest_urls, f"Unexpected URL in detailed section for {case.id}: {url}"
        assert manifest_urls[0] in detail_urls, (
            f"Expected primary source URL {manifest_urls[0]} in detailed section for {case.id}"
        )
        if case.id in ("streaming-updates", "functional-task"):
            for url in manifest_urls:
                assert url in detail_urls, (
                    f"Expected markdown link {url} in detailed section for {case.id}"
                )

    for line in content.splitlines():
        if "Azure verified" in line and "|" in line:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 4 and "Azure verified" in cells[3]:
                cid = cells[0].strip().replace("`", "")
                assert cid in azure_verified_manifest_ids, (
                    f"Unmanifested scenario '{cid}' claims 'Azure verified'"
                )


def test_matrix_doc_describes_merged_prs() -> None:
    content = MATRIX_DOC.read_text(encoding="utf-8")
    for pr_num in (1133, 1134, 1136, 1141):
        pattern = rf"open PR #{pr_num}, not yet merged"
        assert not re.search(pattern, content)


def test_matrix_doc_describes_merged_ci_roster() -> None:
    content = MATRIX_DOC.read_text(encoding="utf-8")
    assert "#1136" in content
    assert "CI parity gate roster" in content
    assert "basic StateGraph" in content
    assert "calculator tools" in content
    assert "streaming updates" in content
