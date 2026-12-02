# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic>=2.7.4,<3"]
# ///
# How to run: make official-inventory
"""Validate inventory coverage against the separately retained source enumeration."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys
from typing import Final

from pydantic import ValidationError

from tools.official_inventory_model import Enumeration, Inventory

ROOT: Final = Path(__file__).resolve().parents[1]
DATA: Final = ROOT / "examples/official_inventory"
VERIFIED: Final = frozenset({"baseline-only", "local-host verified", "Azure verified"})


def validate(inventory_path: Path, enumeration_path: Path) -> tuple[str, ...]:
    """Return structural, evidence-binding and source-accounting errors without network I/O."""
    raw = enumeration_path.read_bytes()
    enumeration = Enumeration.model_validate_json(raw)
    inventory = Inventory.model_validate_json(inventory_path.read_bytes())
    errors: list[str] = []
    if inventory.enumeration_sha256 != sha256(raw).hexdigest():
        errors.append("source enumeration digest mismatch")
    for label, ids in (
        ("source", [item.id for item in enumeration.sources]),
        ("occurrence", [item.id for item in enumeration.occurrences]),
        ("entry", [item.id for item in inventory.entries]),
        ("evidence", [item.id for item in inventory.evidence]),
        ("snippet digest", [item.sha256 for item in inventory.entries]),
    ):
        errors.extend(f"duplicate {label}: {key}" for key, n in Counter(ids).items() if n > 1)
    sources = {item.id: item for item in enumeration.sources}
    occurrences = {item.id: item for item in enumeration.occurrences}
    entries = {item.id: item for item in inventory.entries}
    evidence = {item.id: item for item in inventory.evidence}
    accounted: list[str] = []
    for location in enumeration.occurrences:
        if location.source not in sources:
            errors.append(f"unknown source: {location.id}")
    for entry in inventory.entries:
        accounted.extend(entry.occurrences)
        revisions: set[str] = set()
        for occurrence_id in entry.occurrences:
            occurrence = occurrences.get(occurrence_id)
            if occurrence is None:
                errors.append(f"unknown occurrence: {entry.id}: {occurrence_id}")
                continue
            if occurrence.sha256 != entry.sha256:
                errors.append(f"snippet digest mismatch: {entry.id}: {occurrence_id}")
            if occurrence.source in sources:
                revisions.add(sources[occurrence.source].revision)
        matching = []
        for reference in entry.evidence:
            proof = evidence.get(reference)
            if proof is None or proof.entry_id != entry.id:
                errors.append(f"unbound evidence: {entry.id}: {reference}")
            elif proof.source_revision not in revisions:
                errors.append(f"evidence revision mismatch: {entry.id}: {reference}")
            elif proof.sha256 != entry.sha256:
                errors.append(f"evidence digest mismatch: {entry.id}: {reference}")
            else:
                matching.append(proof)
        if entry.status in VERIFIED and not any(p.status == entry.status for p in matching):
            errors.append(f"missing matching verification evidence: {entry.id}")
        if entry.status in VERIFIED and any(p.substitutions for p in matching):
            errors.append(f"substituted evidence cannot verify original: {entry.id}")
    for proof in inventory.evidence:
        if proof.entry_id not in entries or proof.id not in entries[proof.entry_id].evidence:
            errors.append(f"orphan evidence: {proof.id}")
    errors.extend(
        f"silently dropped occurrence: {key}" for key in occurrences.keys() - set(accounted)
    )
    errors.extend(
        f"multiply accounted occurrence: {key}" for key, n in Counter(accounted).items() if n > 1
    )
    return tuple(errors)


def main(argv: list[str] | None = None) -> int:
    """Validate default files or the supplied inventory/enumeration pair."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) not in (0, 2):
        print("usage: python -m tools.official_inventory [INVENTORY ENUMERATION]", file=sys.stderr)
        return 2
    paths = tuple(map(Path, args)) if args else (DATA / "inventory.json", DATA / "enumeration.json")
    try:
        errors = validate(*paths)
    except (OSError, ValidationError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Official example inventory: source accounting and evidence references valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
