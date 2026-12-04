"""Validate the bounded official-example selection, not execution or source parity."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Annotated, ClassVar, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Status = Literal[
    "unverified",
    "baseline-only",
    "local-host verified",
    "Azure verified",
    "substituted-partial",
    "blocked",
    "unsupported",
]
MANIFEST: Final = Path(__file__).resolve().parents[1] / "examples/official_langgraph_cases.json"


class _Record(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)


class Source(_Record):
    revision: Revision
    urls: Annotated[tuple[Text, ...], Field(min_length=1)]
    attribution: Text
    license: Literal["MIT"]
    license_url: Text

    @model_validator(mode="after")
    def pinned_urls(self) -> Source:
        prefix = f"https://github.com/langchain-ai/docs/blob/{self.revision}/"
        if not all(url.startswith(prefix) for url in (*self.urls, self.license_url)):
            raise PydanticCustomError("unpinned_source", "source/license URLs must pin revision")
        return self


class Case(_Record):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]*$")]
    source: Source
    assembly: Text
    dependencies: Annotated[tuple[Text, ...], Field(min_length=1)]
    model: Text
    backend: Text
    input: Text
    expected_behavior: Text
    status: Status
    evidence: tuple[Text, ...]
    issues: Annotated[
        tuple[Literal[1111, 1112, 1113, 1114, 1115, 1116, 1117, 1165, 1166], ...],
        Field(min_length=1),
    ]
    runner: Text
    limitations: Annotated[tuple[Text, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def evidence_required(self) -> Case:
        if (
            self.status
            in {"baseline-only", "local-host verified", "Azure verified", "substituted-partial"}
            and not self.evidence
        ):
            raise PydanticCustomError("missing_evidence", "execution claims require evidence")
        return self


class Manifest(_Record):
    schema_version: Literal[1]
    universal_coverage: Literal[False]
    scope: Text
    cases: Annotated[tuple[Case, ...], Field(min_length=1)]
    adoption_cases: tuple[Case, ...] = ()

    @model_validator(mode="after")
    def unique_ids(self) -> Manifest:
        cases = (*self.cases, *self.adoption_cases)
        if len({case.id for case in cases}) != len(cases):
            raise PydanticCustomError("duplicate_id", "case ids must be unique")
        return self


def load_manifest(path: Path = MANIFEST) -> Manifest:
    """Parse a manifest; malformed files raise OSError or Pydantic ValidationError."""
    return Manifest.model_validate_json(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    manifest = load_manifest(Path(sys.argv[1]) if len(sys.argv) > 1 else MANIFEST)
    print(f"Validated {len(manifest.cases)} representative cases (not execution evidence).")
