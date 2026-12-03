"""Fail-closed, payload-free evidence for the existing example certifier."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys
from typing import Annotated, ClassVar, Final, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, JsonValue

policy = importlib.import_module(f"{__package__}.parity_policy" if __package__ else "parity_policy")

WIRED: Final = {
    "basic-stategraph": "official_langgraph_basic",
    "calculator-tools": "official_langgraph_calculator",
    "functional-task": "official_langgraph_functional",
    "interrupt-resume": "official_langgraph_interrupt",
    "streaming-updates": "official_langgraph_streaming",
}
DEFERRED: Final = {
    "conversation-postgres": (
        "blocked: no authorized provider or configured Postgres; "
        "legacy fake/Blob checks are not equivalent backend evidence"
    ),
    "parallel-send": "not wired: reducer membership and causal ordering probes",
}
AZURE: Final = "not covered by this change / blocked: no authorization"


class Record(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)


class Observation(Record):
    output: JsonValue
    error: str | None
    events: Annotated[list[JsonValue], Field(min_length=1)]


class Evidence(Record):
    case_id: Literal[
        "basic-stategraph",
        "calculator-tools",
        "functional-task",
        "interrupt-resume",
        "streaming-updates",
    ]
    level: Literal["registered-handler", "local-host"]
    outcome: Literal["pass", "fail", "blocked"]
    blocked_reason: str | None = None
    comparisons: dict[str, bool]
    fingerprints: dict[str, str]
    environment: dict[str, str]
    source_diff: str
    source_sha256: str
    model: str
    inputs: list[dict[str, JsonValue]]
    backend: str = "none"
    diagnostics: dict[str, JsonValue] = Field(default_factory=dict)
    checks: dict[str, JsonValue] = Field(default_factory=dict)
    not_applicable: tuple[str, ...] = (
        "checkpoint state/history: upstream has no checkpointer",
        "interrupt/resume: upstream has no interrupt",
    )


class CaseResult(TypedDict):
    id: str
    status: str
    reason: str
    evidence: list[dict[str, JsonValue]]
    source: dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class BlockedEvidenceError(RuntimeError):
    reason: str

    def __str__(self) -> str:
        return self.reason


def fingerprint(value: JsonValue) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def compare(native: list[Observation], hosted: list[Observation]) -> dict[str, bool]:
    """Missing observations and any changed field fail, including final state in output."""
    if not native or len(native) != len(hosted):
        return {"complete": False}
    return {
        f"{index}:{field}": getattr(left, field) == getattr(right, field)
        for index, (left, right) in enumerate(zip(native, hosted, strict=True))
        for field in Observation.model_fields
    }


def require_evidence(
    path: Path, case_id: str, level: str, *, dependencies: str | None = None
) -> Evidence:
    """A missing, malformed, wrong-case, incomplete or failed report is never a pass."""
    evidence = Evidence.model_validate_json(path.read_text())
    policy.require_fixture(case_id, evidence.source_sha256)
    if dependencies is not None:
        policy.require_dependencies(evidence.environment, dependencies)
    if evidence.case_id == case_id and evidence.level == level and evidence.outcome == "blocked":
        raise BlockedEvidenceError(evidence.blocked_reason or "unspecified prerequisite missing")
    if evidence.case_id == "functional-task":
        raise RuntimeError("functional task/replay parity has no complete hosted evidence")
    expected = {f"{index}:{field}" for index in range(2) for field in Observation.model_fields}
    if case_id == "streaming-updates":
        expected |= {"unsupported_v3_rejected"}
        if level == "registered-handler":
            expected |= {"true_events"}
        else:
            expected |= {"delivery_gate", "delivery_complete"}
    if (
        evidence.case_id != case_id
        or evidence.level != level
        or evidence.outcome != "pass"
        or set(evidence.comparisons) != expected
        or not all(evidence.comparisons.values())
        or set(evidence.fingerprints) != {"native", "hosted"}
        or not evidence.environment
        or not evidence.source_sha256
        or evidence.fingerprints.get("native") != evidence.fingerprints.get("hosted")
    ):
        raise RuntimeError("missing or failed parity evidence")
    return evidence


def manifest_report(
    output: Path, examples: tuple[str, ...], local_host: bool, *, dependencies: str = "current"
) -> bool:
    """Inventory all selected manifest cases, never inherit historical evidence status."""
    # The manifest validator remains the only schema authority. Loading by path keeps
    # the repository src directory off the installed-wheel interpreter's import path.
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "_parity_manifest", root / "tools/official_example_manifest.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("manifest validator unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    manifest = module.load_manifest()
    rows = []
    errors = []
    if not examples or len(set(examples)) != len(examples) or set(examples) - set(WIRED.values()):
        errors.append("empty, duplicate or unknown case selection")
    manifest_examples = {WIRED[case.id] for case in manifest.cases if case.id in WIRED}
    if set(examples) - manifest_examples:
        errors.append("selected case missing from manifest")
    expected_paths = policy.evidence_paths(output, examples, local_host)
    for path in output.rglob("*.json"):
        if path.name.startswith("parity") or path.name.startswith("local-host"):
            if path == output / "parity-summary.json":
                continue
            if path not in expected_paths:
                errors.append(f"unexpected evidence: {path.relative_to(output)}")
    complete = not errors
    for case in manifest.cases:
        row: CaseResult = {
            "id": case.id,
            "status": "unverified",
            "reason": "not selected",
            "evidence": [],
            "source": case.source.model_dump(mode="json"),
        }
        example = WIRED.get(case.id)
        if example is None:
            row["reason"] = DEFERRED[case.id]
            row["status"] = "blocked" if case.id == "conversation-postgres" else "unverified"
        elif example not in examples and case.id in {"functional-task", "interrupt-resume"}:
            row["status"] = "blocked"
            row["reason"] = (
                "known main blocker; not probed in this run: scalar input/replay/state transport"
                if case.id == "functional-task"
                else "known main blocker; not probed in this run: Command resume/v3 transport"
            )
        elif example in examples:
            path = output / example / "parity.json"
            level = "registered-handler"
            try:
                for level, filename in (
                    ("registered-handler", "parity.json"),
                    *(([("local-host", "local-host.json")]) if local_host else []),
                    *(
                        ([("local-host", "local-host-true.json")])
                        if local_host and case.id == "streaming-updates"
                        else []
                    ),
                ):
                    path = output / example / filename
                    evidence = require_evidence(path, case.id, level, dependencies=dependencies)
                    if case.id == "streaming-updates" and level == "local-host":
                        expected_transport = (
                            "true HTTP streaming"
                            if filename == "local-host-true.json"
                            else "buffered SSE"
                        )
                        if evidence.environment.get("transport") != expected_transport:
                            raise RuntimeError("missing distinct streaming transport evidence")
                    row["evidence"].append(evidence.model_dump(mode="json"))
                row["status"] = (
                    "substituted-partial"
                    if case.id == "calculator-tools"
                    else "local-host verified"
                    if local_host
                    else "baseline-only"
                )
                row["reason"] = (
                    "fake-model regression only; original provider blocked: no authorization"
                    if case.id == "calculator-tools"
                    else "native and registered-handler comparison passed"
                )
            except BlockedEvidenceError as error:
                blocked = Evidence.model_validate_json(path.read_text())
                allowed_blocker = (
                    case.id == "streaming-updates"
                    and dependencies == "minimum"
                    and level == "registered-handler"
                    and not local_host
                    and error.reason
                    == (
                        "blocked: installed LangGraph lacks stream version=v2 envelopes "
                        "(type/ns/data)"
                    )
                    and blocked.environment.get("langgraph") == "1.0.0"
                    and blocked.comparisons == {"complete": False}
                    and blocked.diagnostics.get("stream_v2_probe")
                    == [
                        {"refine_topic": {"topic": "ice cream and cats"}},
                        {"generate_joke": {"joke": "This is a joke about ice cream and cats"}},
                    ]
                )
                complete = complete and allowed_blocker
                row["status"] = "blocked"
                row["reason"] = error.reason
                if allowed_blocker:
                    row["evidence"].append(blocked.model_dump(mode="json"))
            except (OSError, ValueError, RuntimeError):
                complete = False
                row["status"] = "blocked"
                row["reason"] = "missing, malformed or failed evidence; not verified"
        rows.append(row)
    (output / "parity-summary.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "azure": AZURE,
                "local_host": "requested" if local_host else "skipped: --local-host not enabled",
                "selected_evidence_complete": complete,
                "dependencies": dependencies,
                "selected_examples": examples,
                "errors": errors,
                "cases": rows,
            },
            indent=2,
        )
        + "\n"
    )
    return complete
