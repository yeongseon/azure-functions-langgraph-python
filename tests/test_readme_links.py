"""README.md is also the PyPI project page, where relative links resolve to 404."""

from __future__ import annotations

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
_REPO = "https://github.com/yeongseon/azure-functions-langgraph-python/"


def test_readme_links_are_absolute_and_point_at_existing_files() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)\s]+)\)", text)

    assert [t for t in targets if not t.startswith(("https://", "http://", "#"))] == []
    for target in targets:
        match = re.match(re.escape(_REPO) + r"(?:blob|tree)/main/([^#]+)", target)
        if match:
            assert (ROOT / match[1]).exists(), target
