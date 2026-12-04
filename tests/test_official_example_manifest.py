from __future__ import annotations

import json

from pydantic import ValidationError
import pytest

from tools.official_example_manifest import Manifest, load_manifest


def test_checked_in_manifest_is_valid() -> None:
    # Given the checked-in selection, when parsed, then it is nonempty and bounded in scope.
    manifest = load_manifest()
    assert manifest.cases
    assert manifest.universal_coverage is False


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("status", "passed", "literal_error"),
        ("assembly", "  ", "string_too_short"),
        ("issues", [9999], "literal_error"),
    ],
)
def test_rejects_invalid_case_field(field: str, value: str | list[int], error: str) -> None:
    # Given a valid selection with a malformed case field.
    manifest = load_manifest()
    case = manifest.cases[0].model_copy(update={field: value})
    document = manifest.model_copy(update={"cases": (case,)})
    # When parsing it, then the field's contract rejects the value.
    with pytest.raises(ValidationError, match=error):
        _ = Manifest.model_validate_json(document.model_dump_json(warnings=False))


@pytest.mark.parametrize("status", ["baseline-only", "local-host verified", "Azure verified"])
def test_rejects_execution_claim_without_evidence(status: str) -> None:
    # Given a verification claim without any supporting record.
    manifest = load_manifest()
    case = manifest.cases[0].model_copy(update={"status": status, "evidence": ()})
    document = manifest.model_copy(update={"cases": (case,)})
    # When parsed, then no execution level can silently pass without evidence.
    with pytest.raises(ValidationError, match="missing_evidence"):
        _ = Manifest.model_validate_json(document.model_dump_json())


@pytest.mark.parametrize("adoption", [False, True])
def test_rejects_duplicate_case_id(adoption: bool) -> None:
    # Given two entries identifying the same case.
    manifest = load_manifest()
    collection = "adoption_cases" if adoption else "cases"
    document = manifest.model_copy(
        update={collection: (*getattr(manifest, collection), manifest.cases[0])}
    )
    # When parsed, then ambiguous identity is rejected.
    with pytest.raises(ValidationError, match="duplicate_id"):
        _ = Manifest.model_validate_json(document.model_dump_json())


def test_rejects_missing_required_field() -> None:
    # Given a selected case with no runnable assembly description.
    document = load_manifest().model_dump(mode="json", exclude={"cases": {0: {"assembly"}}})
    # When parsed, then the incomplete record is rejected.
    with pytest.raises(ValidationError, match="Field required"):
        _ = Manifest.model_validate_json(json.dumps(document))


@pytest.mark.parametrize("field", ["revision", "urls", "license_url"])
def test_rejects_unpinned_provenance(field: str) -> None:
    # Given a mutable revision or a URL that no longer matches the recorded SHA.
    manifest = load_manifest()
    value = {
        "revision": "main",
        "urls": ["https://github.com/langchain-ai/docs/blob/main/example"],
        "license_url": "https://github.com/langchain-ai/docs/blob/main/LICENSE",
    }[field]
    source = manifest.cases[0].source.model_copy(update={field: value})
    case = manifest.cases[0].model_copy(update={"source": source})
    document = manifest.model_copy(update={"cases": (case,)})
    # When parsed, then provenance cannot be represented as pinned.
    with pytest.raises(ValidationError, match="string_pattern_mismatch|unpinned_source"):
        _ = Manifest.model_validate_json(document.model_dump_json(warnings=False))
