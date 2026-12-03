from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Final

from packaging.specifiers import SpecifierSet
from packaging.version import Version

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
    "streaming-updates": (
        "streaming_updates.txt",
        "8e268abd9694744e2b54f851adc8736bc6c33c35896bb2456397ce57b88c82df",
    ),
}
BASELINES: Final = Path(__file__).resolve().parent / "upstream_baselines"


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
            valid = SpecifierSet("==1.0.0").contains(graph, prereleases=False) and SpecifierSet(
                ">=1.0.0,<1.0.9"
            ).contains(prebuilt, prereleases=False)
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
