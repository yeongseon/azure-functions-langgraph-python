from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Final

from packaging.specifiers import SpecifierSet
from packaging.version import Version
from pydantic import JsonValue

FIXTURES: Final = {
    "basic-stategraph": (
        "basic.py",
        "e5d6987438943b8770d278c768cb3d9bfd2f39d6dc3e0d67d36ba02078aa1b1c",
    ),
    "calculator-tools": (
        "calculator-original.txt",
        "b400f434fb27949dfa7d99d910dd19f8835c078d36691e872fc7b97826d683fb",
    ),
    "functional-task": (
        "functional_task.py",
        "ce4b2da999afa337199dbea0afff2e9400c21caa3f1412a43542c76f8074580b",
    ),
    "interrupt-resume": (
        "interrupt-original.txt",
        "4613f5a37c441c989a7376758aed7366346c81e5f79bf728bea32ff7d4f35cde",
    ),
    "interrupt-v3-events": (
        "interrupt-original.txt",
        "4613f5a37c441c989a7376758aed7366346c81e5f79bf728bea32ff7d4f35cde",
    ),
    "streaming-updates": (
        "streaming_updates.txt",
        "8e268abd9694744e2b54f851adc8736bc6c33c35896bb2456397ce57b88c82df",
    ),
    "parallel-send": (
        "parallel_send.txt",
        "6496d5108891e5274963956dfe521ceb16f1be3eab733693e4617baa347063e9",
    ),
}
BASELINES: Final = Path(__file__).resolve().parent / "upstream_baselines"
STREAMING_INPUTS: Final = [
    {"input": value, "stream_mode": "updates", "version": "v2", "config": {}}
    for value in ({"topic": "ice cream"}, {"topic": 7})
]
PUBLISHED_ROSTER: Final = frozenset(
    {
        "official_langgraph_basic",
        "official_langgraph_calculator",
        "official_langgraph_streaming",
        "official_langgraph_parallel",
        "official_langgraph_functional",
        "official_langgraph_interrupt",
    }
)
# The published 0.17.0 wheel carries native command.resume and native_json registration, so the
# published and candidate rosters now match. Upstream v3 events stay unselected.
CI_ROSTER: Final = {
    "published": PUBLISHED_ROSTER,
    "candidate": PUBLISHED_ROSTER,
}


INTERRUPT_CASES: Final = frozenset({"interrupt-resume", "interrupt-v3-events"})
INVOKE_DRIVER: Final = "invoke(Command(resume=...))"


def stream_contract_complete(streams: JsonValue) -> bool:
    """A stream pass needs every expected per-version comparison, strictly true."""
    if not isinstance(streams, dict) or streams.get("outcome") != "pass":
        return False
    versions = streams.get("versions")
    comparisons = streams.get("comparisons")
    if (
        streams.get("checkpoint_inspection") is not True
        or not isinstance(versions, dict)
        or not isinstance(comparisons, dict)
        or set(versions) != {"v1", "v2"}
    ):
        return False
    expected = {"unauthorized", "rejection_preserves_pending_fields"}
    expected |= {
        f"reject:{name}"
        for name in ("missing", "empty-command", "null-resume", "update", "goto", "graph")
    }
    for version, record in versions.items():
        if not isinstance(record, dict):
            return False
        pair = (record.get("upstream"), record.get("hosted"))
        if pair == ("supported", "executed"):
            expected |= {
                f"{version}:{decision}:{name}"
                for decision in (True, False, 0)
                for name in ("identity", "checkpoint", "pending", "pause", "resume", "final")
            }
        elif version == "v2" and pair == ("unsupported", "rejection-confirmed"):
            expected |= {f"v2:{decision}:unsupported-version" for decision in (True, False, 0)}
        else:
            return False
    if versions["v1"] != {"upstream": "supported", "hosted": "executed"}:
        return False
    return set(comparisons) == expected and all(value is True for value in comparisons.values())


def require_interrupt_contract(evidence: dict[str, JsonValue]) -> None:
    """Keep the invoke, per-version stream, upstream v3 and hosted v3 contracts distinct."""
    diagnostics = evidence["diagnostics"]
    checks = evidence["checks"]
    if not isinstance(diagnostics, dict) or not isinstance(checks, dict):
        raise RuntimeError("malformed interrupt contract evidence")
    http_v3 = diagnostics.get("http_v3_events")
    if (
        not isinstance(http_v3, dict)
        or http_v3.get("status") != "unsupported"
        or http_v3.get("rejected") is not True
    ):
        raise RuntimeError("hosted HTTP v3 must be recorded as unsupported and rejected")
    if evidence["outcome"] == "blocked":
        return
    driver = checks.get("native_driver")
    streams = diagnostics.get("streams")
    if evidence["case_id"] == "interrupt-resume":
        if driver != INVOKE_DRIVER or not stream_contract_complete(streams):
            raise RuntimeError("baseline invoke and per-version stream contracts must pass")
    elif not (isinstance(driver, str) and driver.startswith("stream_events(version='v3')")):
        raise RuntimeError("an invoke result is not upstream v3 event evidence")


def required_comparisons(case_id: str, level: str) -> set[str]:
    fields = {"output", "error", "events"}
    if case_id == "functional-task":
        return {"invoke", "continuation", "state", "missing_input", "both_keys"}
    if case_id == "parallel-send":
        return {f"0:{field}" for field in fields} | {
            "hosted_causal_order",
            "values_complete",
            "updates_complete",
            "final_state",
        }
    expected = {f"{index}:{field}" for index in range(2) for field in fields}
    if case_id == "streaming-updates":
        expected |= {"unsupported_v3_rejected"}
        expected |= (
            {"true_events", "unsupported_v3_true_rejected"}
            if level == "registered-handler"
            else {
                "delivery_gate",
                "delivery_complete",
            }
        )
    return expected


def require_streaming_supplement(
    diagnostics: dict[str, JsonValue], environment: dict[str, str], level: str
) -> None:
    versions = ["implicit", "v1"]
    if environment.get("langgraph") != "1.0.0":
        versions.append("v2")
    cases: dict[str, JsonValue] = {
        f"{version}:{scenario}": True
        for version in versions
        for scenario in (
            "updates+custom:default",
            "updates+custom+messages:True",
            "updates:False",
            "messages:True",
        )
    }
    expected: dict[str, JsonValue] = {"multi_mode_events": cases, "unsupported_v3_rejected": True}
    if environment.get("langgraph") == "1.0.0":
        expected["unsupported_v2_rejected"] = True
    if level == "registered-handler":
        expected["multi_mode_true_events"] = cases
        expected["unsupported_v3_true_rejected"] = True
        if environment.get("langgraph") == "1.0.0":
            expected["unsupported_v2_true_rejected"] = True
    if diagnostics.get("supplemental_fake_model") != expected:
        raise RuntimeError("missing or failed candidate multi-mode evidence")


def require_runtime_provenance(environment: dict[str, str]) -> None:
    if any(
        not environment.get(name, "").strip() for name in ("python", "azure-functions-langgraph")
    ):
        raise RuntimeError("missing runtime provenance")


def require_host_provenance(environment: dict[str, str]) -> None:
    worker = json.loads(environment.get("worker_versions", "{}"))
    metadata = {
        "platform",
        "transport",
        "artifact_lane",
        "worker_versions",
        "scope",
        "date",
        "versions",
        "core_tools",
        "azurite",
        "cleanup",
    }
    if (
        not environment.get("core_tools")
        or not environment.get("azurite")
        or not environment.get("cleanup")
        or not isinstance(worker, dict)
        or any(
            not environment.get(name)
            for name in ("python", "azure-functions-langgraph", "langgraph", "langgraph-prebuilt")
        )
        or any(
            worker.get(name) != value for name, value in environment.items() if name not in metadata
        )
    ):
        raise RuntimeError("missing or mismatched worker provenance")


def accepted_streaming_blocker(evidence: dict[str, JsonValue], dependencies: str) -> bool:
    environment = evidence["environment"]
    diagnostics = evidence["diagnostics"]
    return (
        dependencies == "minimum"
        and evidence["case_id"] == "streaming-updates"
        and evidence["outcome"] == "blocked"
        and evidence["blocked_reason"]
        == "blocked: installed LangGraph lacks stream version=v2 envelopes (type/ns/data)"
        and isinstance(environment, dict)
        and environment.get("artifact_lane") == "candidate"
        and environment.get("langgraph") == "1.0.0"
        and evidence["comparisons"] == {"complete": False}
        and evidence["fingerprints"]
        == {
            "native": hashlib.sha256(b"[]").hexdigest(),
            "hosted": hashlib.sha256(b"[]").hexdigest(),
        }
        and evidence["inputs"] == STREAMING_INPUTS
        and isinstance(diagnostics, dict)
        and diagnostics.get("http_v2_rejection")
        == (
            {"buffered": True, "true": True}
            if evidence["level"] == "registered-handler"
            else {"hosted": True}
        )
        and diagnostics.get("stream_v2_probe")
        == [
            {"refine_topic": {"topic": "ice cream and cats"}},
            {"generate_joke": {"joke": "This is a joke about ice cream and cats"}},
        ]
        and (
            evidence["level"] == "registered-handler"
            or diagnostics.get("legacy_v1_delivery")
            == {"delivery_gate": True, "delivery_complete": True}
        )
    )


def require_fixture(case_id: str, source_sha256: str) -> None:
    fixture, digest = FIXTURES[case_id]
    if (
        source_sha256 != digest
        or hashlib.sha256((BASELINES / fixture).read_bytes()).hexdigest() != digest
    ):
        raise RuntimeError("pinned fixture digest drift")


def require_dependencies(environment: dict[str, str], lane: str) -> None:
    graph = Version(environment.get("langgraph", ""))
    prebuilt = Version(environment.get("langgraph-prebuilt", ""))
    match lane:
        case "minimum":
            valid = graph == Version("1.0.0") and SpecifierSet(">=1.0.0,<1.0.9").contains(
                prebuilt, prereleases=False
            )
        case "current":
            valid = (
                SpecifierSet(">=1.0,<2.0").contains(graph, prereleases=False)
                and graph != Version("1.0.0")
                and SpecifierSet(">=1.0.0").contains(prebuilt, prereleases=False)
            )
        case _:
            valid = False
    if not valid:
        raise RuntimeError("resolved dependencies do not match requested lane")


def evidence_paths(output: Path, examples: tuple[str, ...], local_host: bool) -> set[Path]:
    return {
        output / example / filename
        for example in examples
        for filename in (
            "parity.json",
            *(("local-host.json",) if local_host else ()),
            *(
                ("local-host-true.json",)
                if local_host and example == "official_langgraph_streaming"
                else ()
            ),
        )
    }
