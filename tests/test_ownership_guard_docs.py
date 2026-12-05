"""Documentation contracts for the opt-in ownership guard (#790).

The guard is easy to over-describe (it is not fencing) and easy to leave out of the
reference. These checks keep the operator guide, the API reference and the design
record aligned with the code, without pinning prose that is meant to evolve.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from azure_functions_langgraph import locks
from azure_functions_langgraph.locks.guard import OWNERSHIP_GUARD_CONFIG_KEY

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def _slug(heading: str) -> str:
    """Mirror the Markdown toc slug that MkDocs generates for a heading."""
    text = re.sub(r"[^\w\s-]", "", heading.lower().strip())
    return re.sub(r"[-\s]+", "-", text)


def _headings(path: Path) -> set[str]:
    return {
        _slug(match.group(1))
        for match in re.finditer(r"^#{1,6}\s+(.*?)\s*$", path.read_text(), flags=re.MULTILINE)
    }


def _plain(text: str) -> str:
    """Drop bold markers so wording checks do not depend on where the emphasis sits."""
    return text.replace("**", "")


@pytest.mark.parametrize(
    "doc",
    [
        "README.md",
        "docs/production-guide.md",
        "docs/ops-and-apis.md",
        "docs/adapter-reference.md",
        "docs/architecture.md",
    ],
)
def test_every_link_to_a_guard_anchor_resolves(doc: str) -> None:
    # Given: links in the docs that point at the guard sections.
    source = ROOT / doc
    targets = re.findall(r"\(((?:[\w./-]+\.md)?)#(opt-in-[\w-]+)\)", source.read_text())

    # Then: every such link names a heading that exists in its target document.
    for target_doc, anchor in targets:
        path = (source.parent / target_doc) if target_doc else source
        assert anchor in _headings(path.resolve()), (doc, target_doc, anchor)
    if doc != "docs/architecture.md":
        assert targets, f"{doc} no longer links to the guard section"


def test_api_reference_lists_every_public_lock_name() -> None:
    # Given: the public names of the locks package.
    api = (DOCS / "api.md").read_text()

    # Then: each one has a mkdocstrings entry, so a new export cannot ship undocumented.
    for name in locks.__all__:
        assert f"::: azure_functions_langgraph.locks.{name}" in api, name


def test_design_record_names_the_private_key() -> None:
    # Given: the decision record; Then: it records the exact private key
    design = (ROOT / "DESIGN.md").read_text()
    assert (
        OWNERSHIP_GUARD_CONFIG_KEY
        in design[design.index("### 15. Blob stale-writer decision record") :]
    )
