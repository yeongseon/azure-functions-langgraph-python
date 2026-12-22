"""The default-path example, primary examples and install guide share one release line (#793).

The package bound in an example's ``requirements.txt`` is an explicit compatibility decision
(Release Please does not manage it), so this check pins consistency, not currency: a newcomer's
first install must not silently land on an older minor line than the one the other onboarding
artifacts target.
"""

from __future__ import annotations

from pathlib import Path
import re

from packaging.specifiers import SpecifierSet
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENT = re.compile(r"^azure-functions-langgraph(?:\[[^\]]+\])?\s*([<>=!~][^\s#]*)\s*$", re.M)
# The guide's pyproject.toml snippet: an indented, quoted dependency string.
TOML_DEPENDENCY = re.compile(
    r'^\s*"azure-functions-langgraph(?:\[[^\]]+\])?\s*([<>=!~][^"\s]*)"\s*,?\s*$', re.M
)


def _specifiers(text: str, pattern: re.Pattern[str] = REQUIREMENT) -> set[str]:
    return set(pattern.findall(text))


def _primary_examples() -> list[str]:
    source = (ROOT / "scripts" / "certify_primary_examples.py").read_text(encoding="utf-8")
    block = re.search(r"PRIMARY_EXAMPLES: Final = \((.*?)\)", source, re.S)
    assert block is not None
    return re.findall(r'"([a-z0-9_]+)"', block.group(1))


def test_default_path_example_uses_a_single_release_line() -> None:
    requirements = (ROOT / "examples" / "simple_agent" / "requirements.txt").read_text(
        encoding="utf-8"
    )
    assert len(_specifiers(requirements)) == 1


def test_default_path_matches_the_primary_examples() -> None:
    default = _specifiers(
        (ROOT / "examples" / "simple_agent" / "requirements.txt").read_text(encoding="utf-8")
    )
    primary = _primary_examples()
    assert primary == ["azure_openai_agent", "production_persistent_agent"]
    for name in primary:
        text = (ROOT / "examples" / name / "requirements.txt").read_text(encoding="utf-8")
        assert _specifiers(text) == default, name


def test_install_guide_matches_the_default_path_example() -> None:
    default = _specifiers(
        (ROOT / "examples" / "simple_agent" / "requirements.txt").read_text(encoding="utf-8")
    )
    guide = (ROOT / "docs" / "installation.md").read_text(encoding="utf-8")
    # Both installation snippets (requirements.txt and pyproject.toml) must recommend the same line.
    assert _specifiers(guide) == default
    assert _specifiers(guide, TOML_DEPENDENCY) == default
    # The guide must not keep claiming the examples use an older line.
    assert "0.10.0,<0.11" not in guide


def test_every_public_example_admits_the_default_path_release() -> None:
    (default,) = _specifiers(
        (ROOT / "examples" / "simple_agent" / "requirements.txt").read_text(encoding="utf-8")
    )
    (lowest,) = (
        Version(clause.version) for clause in SpecifierSet(default) if clause.operator == ">="
    )
    stale = {}
    for path in sorted((ROOT / "examples").glob("*/requirements.txt")):
        for specifier in _specifiers(path.read_text(encoding="utf-8")):
            if not SpecifierSet(specifier).contains(lowest):
                stale[path.parent.name] = specifier
    assert stale == {}
