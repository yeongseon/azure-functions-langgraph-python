from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys
from types import ModuleType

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


def test_matrix_doc_sync_with_manifest_cases() -> None:
    manifest_mod = _load_manifest_module()
    manifest = manifest_mod.load_manifest(ROOT / "examples/official_langgraph_cases.json")
    content = MATRIX_DOC.read_text(encoding="utf-8")

    manifest_ids = [c.id for c in manifest.cases]

    table_lines = [
        line.strip()
        for line in content.splitlines()
        if any(line.strip().startswith(f"| `{cid}`") for cid in manifest_ids)
    ]
    parsed_rows = []
    for line in table_lines:
        cells = [c.strip() for c in line.split("|")[1:-1]]
        case_id = cells[0].replace("`", "")
        parsed_rows.append((case_id, cells))

    table_ids = [r[0] for r in parsed_rows]
    assert table_ids == manifest_ids

    for case, (_, cells) in zip(manifest.cases, parsed_rows, strict=True):
        status_cell = cells[3]
        assert status_cell == case.status
        source_cell = cells[1]
        assert case.source.revision[:7] in source_cell
        assert f"(`{case.id}`)" in content
        assert case.source.revision in content


def test_matrix_doc_labels_unmerged_prs() -> None:
    content = MATRIX_DOC.read_text(encoding="utf-8")
    for pr_num in (1133, 1134, 1136, 1141):
        pattern = rf"open PR #{pr_num}, not yet merged"
        assert re.search(pattern, content)
