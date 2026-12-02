from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from pydantic import ValidationError
import pytest

from tools.official_inventory import DATA, main, validate
from tools.official_inventory_model import (
    Entry,
    Enumeration,
    Evidence,
    FollowUp,
    Inventory,
    Occurrence,
    Source,
)


@pytest.fixture
def records(tmp_path: Path) -> tuple[Path, Path]:
    source = Source(
        id="docs",
        repository="langchain-ai/docs",
        revision="a" * 40,
        url="https://github.com/langchain-ai/docs",
        license="MIT",
        license_url="https://github.com/langchain-ai/docs/blob/" + "a" * 40 + "/LICENSE",
        archived=False,
        roots=("src/oss/langgraph",),
        extraction_rule="python-units-v1",
        gaps=(),
    )
    occurrence = Occurrence(
        id="docs:example.py:file",
        source="docs",
        path="example.py",
        locator="file",
        url="https://github.com/langchain-ai/docs/blob/" + "a" * 40 + "/example.py",
        sha256="b" * 64,
    )
    enumeration = Enumeration(schema_version=1, sources=(source,), occurrences=(occurrence,))
    enumeration_path = tmp_path / "enumeration.json"
    enumeration_path.write_text(enumeration.model_dump_json())
    entry = Entry(
        id="example",
        sha256="b" * 64,
        occurrences=(occurrence.id,),
        graph_type=("StateGraph",),
        dependencies=("langgraph",),
        models=(),
        backends=(),
        invocation_modes=("invoke",),
        inputs=("message: hello",),
        expected_behavior="Echoes message",
        required_credentials=(),
        adapter_applicability="Compiled graph registration",
        status="Azure verified",
        reason="Historical scoped run",
        evidence=("azure-run",),
        follow_up=FollowUp(category="graph basics", issue=1111, priority="high"),
    )
    evidence = Evidence(
        id="azure-run",
        entry_id=entry.id,
        status="Azure verified",
        references=("https://example.test/evidence",),
        scope="One deployment",
        source_revision=source.revision,
        sha256=entry.sha256,
        substitutions=(),
    )
    inventory = Inventory(
        schema_version=1,
        enumeration_sha256=sha256(enumeration_path.read_bytes()).hexdigest(),
        scope="Fixture",
        known_gaps=(),
        evidence=(evidence,),
        entries=(entry,),
    )
    path = tmp_path / "inventory.json"
    path.write_text(inventory.model_dump_json())
    return path, enumeration_path


def test_validate_accepts_bound_evidence_when_coverage_is_complete(
    records: tuple[Path, Path],
) -> None:
    # Given complete source accounting and a matching immutable revision.
    # When validating, then no contract violation is reported.
    assert validate(*records) == ()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("drop", "silently dropped"),
        ("duplicate-entry", "duplicate entry"),
        ("duplicate-source", "duplicate source"),
        ("duplicate-occurrence", "duplicate occurrence"),
        ("duplicate-evidence", "duplicate evidence"),
        ("duplicate-digest", "duplicate snippet digest"),
        ("multiply-accounted", "multiply accounted"),
        ("unknown-occurrence", "unknown occurrence"),
        ("unknown-source", "unknown source"),
        ("digest", "snippet digest mismatch"),
        ("enumeration-digest", "source enumeration digest mismatch"),
        ("missing-evidence", "missing matching verification evidence"),
        ("wrong-tier", "missing matching verification evidence"),
        ("wrong-entry", "unbound evidence"),
        ("unknown-reference", "unbound evidence"),
        ("wrong-revision", "evidence revision mismatch"),
        ("wrong-proof-digest", "evidence digest mismatch"),
        ("substitution", "substituted evidence"),
        ("orphan", "orphan evidence"),
    ],
)
def test_validate_rejects_false_claims_when_records_are_changed(
    records: tuple[Path, Path],
    change: str,
    message: str,
) -> None:
    # Given a valid record, corrupt one independently checked relationship.
    path, enumeration_path = records
    inventory = json.loads(path.read_text())
    enumeration = json.loads(enumeration_path.read_text())
    entry = inventory["entries"][0]
    proof = inventory["evidence"][0]
    mutations = {
        "drop": lambda: entry.update(occurrences=["absent"]),
        "duplicate-entry": lambda: inventory["entries"].append(entry.copy()),
        "duplicate-source": lambda: enumeration["sources"].append(enumeration["sources"][0]),
        "duplicate-occurrence": lambda: enumeration["occurrences"].append(
            enumeration["occurrences"][0]
        ),
        "duplicate-evidence": lambda: inventory["evidence"].append(proof.copy()),
        "duplicate-digest": lambda: inventory["entries"].append({**entry, "id": "other"}),
        "multiply-accounted": lambda: entry.update(occurrences=[*entry["occurrences"]] * 2),
        "unknown-occurrence": lambda: entry.update(occurrences=["unknown"]),
        "unknown-source": lambda: enumeration["occurrences"][0].update(source="unknown"),
        "digest": lambda: entry.update(sha256="c" * 64),
        "enumeration-digest": lambda: inventory.update(enumeration_sha256="c" * 64),
        "missing-evidence": lambda: entry.update(evidence=[]),
        "wrong-tier": lambda: proof.update(status="local-host verified"),
        "wrong-entry": lambda: proof.update(entry_id="another"),
        "unknown-reference": lambda: entry.update(evidence=["missing"]),
        "wrong-revision": lambda: proof.update(source_revision="d" * 40),
        "wrong-proof-digest": lambda: proof.update(sha256="d" * 64),
        "substitution": lambda: proof.update(substitutions=["fake model"]),
        "orphan": lambda: inventory["evidence"].append({**proof, "id": "unused"}),
    }
    mutations[change]()
    enumeration_path.write_text(json.dumps(enumeration))
    if change != "enumeration-digest":
        inventory["enumeration_sha256"] = sha256(enumeration_path.read_bytes()).hexdigest()
    path.write_text(json.dumps(inventory))
    # When validating, then the mutation cannot be counted as verified coverage.
    assert any(message in error for error in validate(*records))


@pytest.mark.parametrize("field", ["status", "inputs", "expected_behavior", "follow_up"])
def test_validate_rejects_invalid_fields_when_parsing_json(
    records: tuple[Path, Path],
    field: str,
) -> None:
    # Given a missing required field or an unknown status at the JSON boundary.
    path, _ = records
    inventory = json.loads(path.read_text())
    if field == "status":
        inventory["entries"][0][field] = "passes"
    else:
        del inventory["entries"][0][field]
    path.write_text(json.dumps(inventory))
    # When validating, then malformed input fails before relational checks.
    with pytest.raises(ValidationError):
        validate(*records)


def test_checked_in_inventory_accounts_for_all_enumerated_units() -> None:
    # Given the retained upstream enumeration, when validating the committed inventory,
    # then no enumerated unit is missing, multiply classified or falsely verified.
    assert validate(DATA / "inventory.json", DATA / "enumeration.json") == ()


def test_cli_succeeds_when_files_are_valid(records: tuple[Path, Path]) -> None:
    # Given valid files, when invoking the CLI boundary, then it succeeds.
    assert main([str(path) for path in records]) == 0


@pytest.mark.parametrize("args", [["unexpected"], ["missing.json", "missing-enumeration.json"]])
def test_cli_fails_when_arguments_or_files_are_invalid(args: list[str]) -> None:
    # Given invalid CLI input, when invoking, then success is never reported.
    assert main(args) != 0


def test_cli_fails_when_evidence_is_missing(records: tuple[Path, Path]) -> None:
    # Given structurally valid but unproven verification.
    path, _ = records
    path.write_text(path.read_text().replace('"evidence":["azure-run"]', '"evidence":[]'))
    # When invoking, then the process status reflects validation failure.
    assert main([str(item) for item in records]) == 1


def test_cli_fails_when_json_is_invalid(records: tuple[Path, Path]) -> None:
    # Given malformed JSON, when invoking, then parsing cannot report success.
    records[0].write_text("{")
    assert main([str(item) for item in records]) == 1
