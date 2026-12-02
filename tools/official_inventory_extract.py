"""Deterministic metadata-only extraction; never imports or executes upstream code."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from pydantic import BaseModel, ConfigDict

from tools.official_inventory_model import Occurrence, Source

FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\n]*)\n(.*?)^[ \t]*\1[ \t]*$", re.M | re.S)
IMPORT = re.compile(r"(?:from\s+[\"']|import\s+[\"']|src=[\"'])([/\w.-]+\.mdx)")


class Cell(BaseModel):
    model_config = ConfigDict(extra="ignore")
    cell_type: str
    source: str | list[str]


class Notebook(BaseModel):
    model_config = ConfigDict(extra="ignore")
    cells: tuple[Cell, ...]


@dataclass(frozen=True, slots=True)
class Unit:
    locator: str
    code: str


def normalize(code: str) -> str:
    """Normalize line endings and trailing whitespace only, preserving Python indentation."""
    return "\n".join(line.rstrip() for line in code.splitlines()).strip("\n") + "\n"


def extract(path: Path) -> tuple[Unit, ...]:
    """Keep every nonempty Python file, notebook cell/assembly and Python fenced variant."""
    text = path.read_text(encoding="utf-8")
    match path.suffix:
        case ".py":
            return (Unit("file", normalize(text)),) if text.strip() else ()
        case ".ipynb":
            notebook = Notebook.model_validate_json(text)
            cells = tuple(
                Unit(f"cell-{index}", normalize("".join(cell.source)))
                for index, cell in enumerate(notebook.cells)
                if cell.cell_type == "code" and "".join(cell.source).strip()
            )
            return (
                (*cells, Unit("notebook-assembly", "\n".join(c.code for c in cells)))
                if cells
                else ()
            )
        case ".md" | ".mdx":
            return tuple(
                Unit(f"L{text.count(chr(10), 0, match.start()) + 1}", normalize(match[3]))
                for match in FENCE.finditer(text)
                if match[2].split()
                and match[2].split()[0] in {"py", "python", "python3"}
                and match[3].strip()
            )
        case _:
            return ()


def source_files(root: Path, source: Source) -> tuple[Path, ...]:
    """Expand pinned roots plus recursively imported MDX snippets with deterministic ordering."""
    pending = [root / name for name in source.roots]
    files: set[Path] = set()
    visited: set[Path] = set()
    while pending:
        path = pending.pop().resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError(f"source path escapes checkout: {path}")
        if path in visited:
            continue
        visited.add(path)
        if path.is_dir():
            pending.extend(sorted(path.iterdir()))
            continue
        if path in files or path.suffix not in {".py", ".ipynb", ".md", ".mdx"}:
            continue
        if not path.is_file():
            raise FileNotFoundError(path)
        files.add(path)
        if path.suffix == ".mdx":
            for name in IMPORT.findall(path.read_text(encoding="utf-8")):
                imported = (
                    root / "src" / name.lstrip("/") if name.startswith("/") else path.parent / name
                )
                if imported.resolve().is_relative_to(root.resolve()):
                    pending.append(imported)
    return tuple(sorted(files))


def enumerate_source(root: Path, source: Source) -> tuple[Occurrence, ...]:
    """Extract exact content identities, retaining all locations before deduplication."""
    occurrences = []
    for path in source_files(root, source):
        relative = path.relative_to(root).as_posix()
        for unit in extract(path):
            occurrences.append(
                Occurrence(
                    id=f"{source.id}:{relative}:{unit.locator}",
                    source=source.id,
                    path=relative,
                    locator=unit.locator,
                    url=f"https://github.com/{source.repository}/blob/{source.revision}/{relative}#{unit.locator}",
                    sha256=sha256(unit.code.encode()).hexdigest(),
                )
            )
    for index, paths in enumerate(source.assemblies):
        for name in paths:
            if not (root / name).resolve().is_relative_to(root.resolve()):
                raise ValueError(f"assembly path escapes checkout: {name}")
        code = "\n".join(unit.code for name in paths for unit in extract(root / name))
        occurrences.append(
            Occurrence(
                id=f"{source.id}:assembly-{index}",
                source=source.id,
                path=paths[0],
                locator=f"assembly-{index}",
                url=f"https://github.com/{source.repository}/tree/{source.revision}",
                sha256=sha256(code.encode()).hexdigest(),
            )
        )
    return tuple(occurrences)


def check_checkout(root: Path, source: Source) -> None:
    """Reject wrong revisions before trusting a fresh source enumeration."""
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_MASTER": "1"},
    ).stdout.strip()
    if revision != source.revision:
        raise ValueError(f"wrong checkout revision: {source.id}: {revision}")
    dirty = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_MASTER": "1"},
    ).stdout
    if dirty:
        raise ValueError(f"source checkout must be clean: {source.id}")


def main(argv: list[str] | None = None) -> int:
    """Compare a fresh extraction of a pinned checkout with the retained enumeration."""
    import sys

    from tools.official_inventory import DATA
    from tools.official_inventory_model import Enumeration

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(
            "usage: python -m tools.official_inventory_extract SOURCE_ID CHECKOUT", file=sys.stderr
        )
        return 2
    enumeration = Enumeration.model_validate_json((DATA / "enumeration.json").read_bytes())
    source = next((s for s in enumeration.sources if s.id == args[0]), None)
    if source is None:
        print("unknown source", file=sys.stderr)
        return 2
    try:
        root = Path(args[1])
        check_checkout(root, source)
        actual = enumerate_source(root, source)
        expected = tuple(o for o in enumeration.occurrences if o.source == source.id)
        if actual != expected:
            print("source enumeration changed", file=sys.stderr)
            return 1
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps({"source": source.id, "occurrences": len(actual), "match": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
