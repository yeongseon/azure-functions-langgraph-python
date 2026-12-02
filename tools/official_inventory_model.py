"""Versioned boundary models for upstream example metadata, not runtime support claims."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Text = Annotated[str, Field(min_length=1)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Revision = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
Status = Literal[
    "unverified",
    "baseline-only",
    "local-host verified",
    "Azure verified",
    "substituted/partial",
    "blocked",
    "unsupported",
]
Category = Literal[
    "Functional API",
    "commands/interrupts",
    "streaming",
    "persistence",
    "subgraphs",
    "parallelism",
    "fault recovery",
    "real applications",
    "graph basics",
    "tool calling",
]


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Source(Record):
    id: Text
    repository: Text
    revision: Revision
    url: Text
    license: Text
    license_url: Text
    archived: bool
    roots: tuple[Text, ...] = Field(min_length=1)
    extraction_rule: Literal["python-units-v1"]
    gaps: tuple[Text, ...]
    assemblies: tuple[Annotated[tuple[Text, ...], Field(min_length=1)], ...] = ()

    @field_validator("roots")
    @classmethod
    def relative_roots(cls, paths: tuple[str, ...]) -> tuple[str, ...]:
        for path in paths:
            if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts:
                raise ValueError(f"source path must be checkout-relative: {path}")
        return paths

    @field_validator("assemblies")
    @classmethod
    def relative_assemblies(
        cls, groups: tuple[tuple[str, ...], ...]
    ) -> tuple[tuple[str, ...], ...]:
        for paths in groups:
            cls.relative_roots(paths)
        return groups


class Occurrence(Record):
    id: Text
    source: Text
    path: Text
    locator: Text
    url: Text
    sha256: Digest


class Enumeration(Record):
    schema_version: Literal[1]
    sources: tuple[Source, ...] = Field(min_length=1)
    occurrences: tuple[Occurrence, ...] = Field(min_length=1)


class Evidence(Record):
    id: Text
    entry_id: Text
    status: Status
    references: tuple[Annotated[str, Field(pattern=r"^https://\S+$")], ...] = Field(min_length=1)
    scope: Text
    source_revision: Revision
    sha256: Digest
    substitutions: tuple[Text, ...]


class FollowUp(Record):
    category: Category
    issue: Annotated[int, Field(ge=1111, le=1122)]
    priority: Literal["high", "medium", "low"]


class Entry(Record):
    id: Text
    sha256: Digest
    occurrences: tuple[Text, ...] = Field(min_length=1)
    graph_type: tuple[Text, ...] = Field(min_length=1)
    dependencies: tuple[Text, ...]
    models: tuple[Text, ...]
    backends: tuple[Text, ...]
    invocation_modes: tuple[Text, ...]
    inputs: tuple[Text, ...]
    expected_behavior: Text
    required_credentials: tuple[Text, ...]
    adapter_applicability: Text
    status: Status
    reason: Text
    evidence: tuple[Text, ...]
    follow_up: FollowUp


class Inventory(Record):
    schema_version: Literal[1]
    enumeration_sha256: Digest
    scope: Text
    known_gaps: tuple[Text, ...]
    evidence: tuple[Evidence, ...]
    entries: tuple[Entry, ...] = Field(min_length=1)
