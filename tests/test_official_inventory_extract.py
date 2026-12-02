from __future__ import annotations

import json
from pathlib import Path
import subprocess

from pydantic import ValidationError
import pytest

from tools.official_inventory_extract import check_checkout, enumerate_source, extract, source_files
from tools.official_inventory_model import Source


@pytest.fixture
def source() -> Source:
    return Source(
        id="test",
        repository="langchain-ai/docs",
        revision="a" * 40,
        url="https://github.com/langchain-ai/docs",
        license="MIT",
        license_url="https://github.com/langchain-ai/docs/blob/" + "a" * 40 + "/LICENSE",
        archived=False,
        roots=("page.mdx",),
        extraction_rule="python-units-v1",
        gaps=(),
    )


def test_extract_keeps_variants_when_fences_are_nested(tmp_path: Path) -> None:
    # Given indented sync/async fences and a non-Python fence.
    path = tmp_path / "page.mdx"
    path.write_text(
        "  ```python sync\n  graph.invoke({})  \n  ```\n\n"
        "```javascript\nignore()\n```\n\n~~~py async\nawait graph.ainvoke({})\n~~~\n"
    )
    # When extracting, then both Python variants keep distinct source locators.
    units = extract(path)
    assert [(u.locator, u.code) for u in units] == [
        ("L1", "  graph.invoke({})\n"),
        ("L9", "await graph.ainvoke({})\n"),
    ]


def test_extract_keeps_cells_and_assembly_when_notebook_has_setup(tmp_path: Path) -> None:
    # Given two executable cells separated by Markdown and an empty cell.
    path = tmp_path / "sample.ipynb"
    path.write_text(
        json.dumps(
            {
                "cells": [
                    {"cell_type": "code", "source": ["x = 1\n"]},
                    {"cell_type": "markdown", "source": "Explanation"},
                    {"cell_type": "code", "source": "print(x)\n"},
                    {"cell_type": "code", "source": []},
                ]
            }
        )
    )
    # When extracting, then setup-dependent runnable assembly is not silently discarded.
    assert [u.locator for u in extract(path)] == ["cell-0", "cell-2", "notebook-assembly"]


def test_source_files_follows_imports_when_snippets_are_shared(
    tmp_path: Path, source: Source
) -> None:
    # Given recursive imports, a cycle, and one shared snippet.
    (tmp_path / "src").mkdir()
    (tmp_path / "src/snippets").mkdir()
    page = tmp_path / "page.mdx"
    page.write_text("import Sample from '/snippets/sample.mdx';\n")
    sample = tmp_path / "src/snippets/sample.mdx"
    sample.write_text("import Page from '../../page.mdx';\n```python\nprint(1)\n```\n")
    # When expanding source paths, then imported code is included exactly once.
    assert source_files(tmp_path, source) == (page, sample)


def test_enumerate_deduplicates_by_content_without_losing_locations(
    tmp_path: Path, source: Source
) -> None:
    # Given identical Python content at two source positions.
    (tmp_path / "page.mdx").write_text("```python\nprint(1)\n```\n```python\nprint(1)\n```\n")
    # When enumerating, then distinct occurrences share a content identity.
    records = enumerate_source(tmp_path, source)
    assert len(records) == 2
    assert records[0].id != records[1].id
    assert records[0].sha256 == records[1].sha256


def test_source_files_fails_when_import_is_missing(tmp_path: Path, source: Source) -> None:
    # Given a deleted source page, when extracting, then disappearance fails explicitly.
    with pytest.raises(FileNotFoundError):
        source_files(tmp_path, source)


def test_extract_handles_empty_and_non_python_files(tmp_path: Path) -> None:
    # Given blank and non-executable files, when extracting, then neither becomes a fake example.
    path = tmp_path / "blank.py"
    path.write_text("")
    assert extract(path) == ()
    path = tmp_path / "data.json"
    path.write_text("{}")
    assert extract(path) == ()


def test_extract_keeps_python_file_as_one_unit(tmp_path: Path) -> None:
    # Given a script, when extracting, then code is retained only in memory for hashing.
    path = tmp_path / "graph.py"
    path.write_text("print(1)\r\n")
    assert extract(path)[0].code == "print(1)\n"


def test_extract_handles_notebook_without_code(tmp_path: Path) -> None:
    # Given an empty notebook, when extracting, then no empty assembly is invented.
    path = tmp_path / "empty.ipynb"
    path.write_text('{"cells":[]}')
    assert extract(path) == ()


def test_source_files_expands_directory_roots(tmp_path: Path, source: Source) -> None:
    # Given a directory root containing code and an asset.
    (tmp_path / "graph.py").write_text("print(1)\n")
    (tmp_path / "asset.txt").write_text("asset")
    directory_source = source.model_copy(update={"roots": (".",)})
    # When expanding, then the asset is not treated as executable Python.
    assert source_files(tmp_path, directory_source) == (tmp_path / "graph.py",)


def test_enumerate_includes_explicit_assembly(tmp_path: Path, source: Source) -> None:
    # Given an explicitly declared multi-step assembly.
    (tmp_path / "page.mdx").write_text("```python\nx = 1\n```\n")
    assembled_source = source.model_copy(update={"assemblies": (("page.mdx",),)})
    # When enumerating, then the runnable assembly receives its own occurrence.
    assert enumerate_source(tmp_path, assembled_source)[-1].locator == "assembly-0"


@pytest.mark.parametrize("revision,dirty", [("b" * 40, ""), ("a" * 40, " M page.mdx")])
def test_checkout_rejects_wrong_revision_or_dirty_content(
    tmp_path: Path,
    source: Source,
    monkeypatch: pytest.MonkeyPatch,
    revision: str,
    dirty: str,
) -> None:
    # Given git metadata reporting an untrusted source tree (no network or real git mutation).
    def run(
        command: list[str], **kwargs: str | bool | dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command, 0, stdout=revision if "rev-parse" in command else dirty
        )

    monkeypatch.setattr(subprocess, "run", run)
    # When checking the source, then stale or modified content cannot count as a pinned refresh.
    with pytest.raises(ValueError):
        check_checkout(tmp_path, source)


@pytest.mark.parametrize("paths", [[], ["../outside.py"], ["/outside.py"]])
def test_source_rejects_invalid_assembly_paths(source: Source, paths: list[str]) -> None:
    raw = source.model_dump()
    raw["assemblies"] = [paths]
    with pytest.raises(ValidationError):
        Source.model_validate_json(json.dumps(raw))


def test_source_traversal_terminates_on_directory_symlink_cycle(
    tmp_path: Path,
    source: Source,
) -> None:
    (tmp_path / "cycle").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "graph.py").write_text("print(1)\n")
    source = source.model_copy(update={"roots": (".",)})
    assert source_files(tmp_path, source) == (tmp_path / "graph.py",)


def test_source_traversal_rejects_symlink_escape(tmp_path: Path, source: Source) -> None:
    (tmp_path / "escape").symlink_to(tmp_path.parent, target_is_directory=True)
    source = source.model_copy(update={"roots": (".",)})
    with pytest.raises(ValueError, match="escapes checkout"):
        source_files(tmp_path, source)


def test_assembly_rejects_symlink_escape(tmp_path: Path, source: Source) -> None:
    (tmp_path / "page.mdx").write_text("```python\nx = 1\n```\n")
    (tmp_path / "escape.py").symlink_to(tmp_path.parent / "outside.py")
    source = source.model_copy(update={"assemblies": (("escape.py",),)})
    with pytest.raises(ValueError, match="assembly path escapes"):
        enumerate_source(tmp_path, source)


def test_assembly_rejects_missing_file(tmp_path: Path, source: Source) -> None:
    (tmp_path / "page.mdx").write_text("```python\nx = 1\n```\n")
    source = source.model_copy(update={"assemblies": (("missing.py",),)})
    with pytest.raises(FileNotFoundError):
        enumerate_source(tmp_path, source)
