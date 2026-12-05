"""Fail-closed, payload-free evidence for the existing example certifier."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys
from typing import Annotated, ClassVar, Final, Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field, JsonValue

policy = importlib.import_module(f"{__package__}.parity_policy" if __package__ else "parity_policy")

WIRED: Final = {
    "basic-stategraph": "official_langgraph_basic",
    "calculator-tools": "official_langgraph_calculator",
    "functional-task": "official_langgraph_functional",
    "interrupt-resume": "official_langgraph_interrupt",
    "streaming-updates": "official_langgraph_streaming",
    "parallel-send": "official_langgraph_parallel",
}
# Separately selectable evidence for one manifest case; never inherits its sibling's outcome.
SEPARATE: Final = {"interrupt-v3-events": ("interrupt-resume", "official_langgraph_interrupt_v3")}
# Promoted cases whose evidence carries host inventory and artifact-lane provenance.
PROVENANCE_CASES: Final = frozenset(
    {
        "streaming-updates",
        "parallel-send",
        "functional-task",
        "interrupt-resume",
        "interrupt-v3-events",
    }
)
DEFERRED: Final = {
    "conversation-postgres": (
        "blocked: no authorized provider or configured Postgres; "
        "legacy fake/Blob checks are not equivalent backend evidence"
    ),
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
        "interrupt-v3-events",
        "streaming-updates",
        "parallel-send",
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
    contracts: NotRequired[dict[str, JsonValue]]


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
    path: Path,
    case_id: str,
    level: str,
    *,
    dependencies: str | None = None,
    artifact_lane: str | None = None,
) -> Evidence:
    """A missing, malformed, wrong-case, incomplete or failed report is never a pass."""
    evidence = Evidence.model_validate_json(path.read_text())
    policy.require_runtime_provenance(evidence.environment)
    if case_id == "streaming-updates":
        version = "v1" if evidence.environment.get("artifact_lane") == "published" else "v2"
        expected_inputs = [{**payload, "version": version} for payload in policy.STREAMING_INPUTS]
        if evidence.inputs != expected_inputs:
            raise RuntimeError("official stream inputs do not match the artifact lane contract")
    policy.require_fixture(case_id, evidence.source_sha256)
    if dependencies is not None:
        policy.require_dependencies(evidence.environment, dependencies)
    if case_id in PROVENANCE_CASES and level == "local-host":
        policy.require_host_provenance(evidence.environment)
    if case_id in PROVENANCE_CASES and artifact_lane is not None:
        if evidence.environment.get("artifact_lane") != artifact_lane:
            raise RuntimeError("evidence artifact lane mismatch")
        if case_id == "streaming-updates" and artifact_lane == "candidate":
            policy.require_streaming_supplement(evidence.diagnostics, evidence.environment, level)
    if evidence.case_id == case_id and evidence.level == level and evidence.outcome == "blocked":
        raise BlockedEvidenceError(evidence.blocked_reason or "unspecified prerequisite missing")
    if case_id in policy.INTERRUPT_CASES:
        policy.require_interrupt_contract(evidence.model_dump(mode="json"))
    expected = policy.required_comparisons(case_id, level)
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
    output: Path,
    examples: tuple[str, ...],
    local_host: bool,
    *,
    dependencies: str = "current",
    artifact_lane: str | None = None,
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
    selectable = set(WIRED.values()) | {example for _, example in SEPARATE.values()}
    if not examples or len(set(examples)) != len(examples) or set(examples) - selectable:
        errors.append("empty, duplicate or unknown case selection")
    manifest_examples = {WIRED[case.id] for case in manifest.cases if case.id in WIRED}
    manifest_examples |= {
        example for parent, example in SEPARATE.values() if WIRED[parent] in manifest_examples
    }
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
                    try:
                        evidence = require_evidence(
                            path,
                            case.id,
                            level,
                            dependencies=dependencies,
                            artifact_lane=artifact_lane,
                        )
                    except BlockedEvidenceError:
                        evidence = Evidence.model_validate_json(path.read_text())
                        if not policy.accepted_streaming_blocker(
                            evidence.model_dump(mode="json"), dependencies
                        ):
                            raise
                    if case.id == "streaming-updates" and level == "local-host":
                        expected_transport = (
                            "true HTTP streaming"
                            if filename == "local-host-true.json"
                            else "buffered SSE"
                        )
                        if evidence.environment.get("transport") != expected_transport:
                            raise RuntimeError("missing distinct streaming transport evidence")
                    row["evidence"].append(evidence.model_dump(mode="json"))
                blocked = any(item["outcome"] == "blocked" for item in row["evidence"])
                row["status"] = (
                    "blocked"
                    if blocked
                    else "substituted-partial"
                    if case.id == "calculator-tools"
                    else "local-host verified"
                    if local_host
                    else "baseline-only"
                )
                row["reason"] = (
                    "official updates/v2 blocked; separate legacy evidence is not v2 parity"
                    if blocked
                    else "fake-model regression only; original provider blocked: no authorization"
                    if case.id == "calculator-tools"
                    else "native and registered-handler comparison passed"
                )
            except BlockedEvidenceError as error:
                complete = False
                row["status"] = "blocked"
                row["reason"] = error.reason
            except (OSError, ValueError, RuntimeError):
                complete = False
                row["status"] = "blocked"
                row["reason"] = "missing, malformed or failed evidence; not verified"
        if case.id == "interrupt-resume":
            separate = SEPARATE["interrupt-v3-events"][1] in examples
            v3_state, v3_rows = "not requested; separate selection", []
            if separate:
                v3_state = "not verified: missing, malformed or failed evidence"
                try:
                    for level, filename in (
                        ("registered-handler", "parity.json"),
                        *(([("local-host", "local-host.json")]) if local_host else []),
                    ):
                        path = output / SEPARATE["interrupt-v3-events"][1] / filename
                        try:
                            v3_evidence = require_evidence(
                                path,
                                "interrupt-v3-events",
                                level,
                                dependencies=dependencies,
                                artifact_lane=artifact_lane,
                            )
                        except BlockedEvidenceError as blocked_error:
                            v3_evidence = Evidence.model_validate_json(path.read_text())
                            v3_state = blocked_error.reason
                            complete = False
                            v3_rows.append(v3_evidence.model_dump(mode="json"))
                            break
                        v3_rows.append(v3_evidence.model_dump(mode="json"))
                        v3_state = "pass"
                except (OSError, ValueError, RuntimeError):
                    complete = False
                    v3_state = "not verified: missing, malformed or failed evidence"
                if v3_state != "pass":
                    row["status"], row["reason"] = "blocked", v3_state
                row["evidence"].extend(v3_rows)
            base = [
                Evidence.model_validate(item)
                for item in row["evidence"]
                if item["case_id"] == "interrupt-resume"
            ]
            streams = base[0].diagnostics.get("streams") if base else None
            row["contracts"] = {
                "invoke_resume": base[0].outcome if base else "not selected",
                "streams": streams.get("outcome") if isinstance(streams, dict) else "not selected",
                "v3_events": v3_state,
                "hosted_http_v3": "unsupported; no native HTTP v3 event contract",
            }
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
