from __future__ import annotations

import logging
from pathlib import Path
import runpy
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("probe", ["official_langchain_agent", "official_deep_agents"])
@pytest.mark.parametrize("options", [["--parity", "--true-streaming"], []])
def test_adoption_invalid_host_flags_preserve_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, probe: str, options: list[str]
) -> None:
    # Given a prior report and unsupported adoption flags for either probe.
    path = tmp_path / "report.json"
    path.write_text("previous report")
    monkeypatch.setattr(
        sys,
        "argv",
        ["certify_upstream_host.py", probe, "--evidence", str(path), *options],
    )
    # When argument validation rejects the invocation, then its evidence is unchanged.
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_host.py"), run_name="__main__")
    assert result.value.code == 2
    assert path.read_text(encoding="utf-8") == "previous report"


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
@pytest.mark.parametrize("option", ["--help", "--unknown-option", "--evidence"])
def test_deep_usage_errors_preserve_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str, option: str
) -> None:
    # Given an old report and a command that will not start a valid invocation.
    path = tmp_path / "report.json"
    path.write_text("previous report")
    monkeypatch.setattr(
        sys, "argv", [runner, "official_deep_agents", "--parity", "--evidence", str(path), option]
    )
    # When parsing ends, then the prior report remains untouched.
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    assert result.value.code == (0 if option == "--help" else 2)
    assert path.read_text(encoding="utf-8") == "previous report"


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
def test_deep_import_failure_invalidates_only_selected_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str
) -> None:
    # Given two evidence paths and an unavailable runtime dependency.
    overridden, selected = tmp_path / "old.json", tmp_path / "new.json"
    for path in (overridden, selected):
        path.write_text("previous report")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.delitem(sys.modules, "certify_upstream_examples", raising=False)
    monkeypatch.setitem(sys.modules, "azure.functions", None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            runner,
            "official_deep_agents",
            "--parity",
            "--evidence",
            str(overridden),
            "--evidence",
            str(selected),
        ],
    )
    # When imports fail after successful parsing, then only this invocation's output expires.
    with pytest.raises(ModuleNotFoundError):
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    assert overridden.read_text(encoding="utf-8") == "previous report"
    assert not selected.exists()


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
@pytest.mark.parametrize("symlink", [False, True])
def test_deep_invalid_parent_or_symlink_never_deletes_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str, symlink: bool
) -> None:
    # Given a protected report behind an invalid output spelling or symbolic link.
    protected = tmp_path / "protected.json"
    protected.write_text("previous report")
    path = tmp_path / "link.json" if symlink else tmp_path / "absent" / ".." / protected.name
    if symlink:
        path.symlink_to(protected)
    monkeypatch.setattr(
        sys, "argv", [runner, "official_deep_agents", "--parity", "--evidence", str(path)]
    )
    # When output validation fails, then it cannot erase the protected report.
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    assert result.value.code == 2
    assert protected.read_text(encoding="utf-8") == "previous report"


def test_deep_failed_handler_report_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import importlib

    import azure_functions_langgraph

    # Given the existing runner returning an explicit failed comparison.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    parity = importlib.import_module("certify_parity")
    monkeypatch.setattr(logging, "disable", lambda level: None)

    class FailedReport:
        outcome = "fail"

        def model_dump_json(self, *, indent: int) -> str:
            return '{"outcome":"fail","comparisons":{"0:output":false}}'

    monkeypatch.setattr(parity, "run", lambda example: FailedReport())
    monkeypatch.setattr(azure_functions_langgraph, "__file__", str(tmp_path / "installed.py"))
    path = tmp_path / "report.json"
    path.write_text('{"outcome":"pass"}')
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "certify_upstream_examples.py",
            "official_deep_agents",
            "--parity",
            "--evidence",
            str(path),
        ],
    )
    # When CLI writes the failed comparison, then it exits nonzero, never retaining pass.
    with pytest.raises(SystemExit, match="comparison failed"):
        runpy.run_path(str(ROOT / "scripts/certify_upstream_examples.py"), run_name="__main__")
    assert '"fail"' in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("status,worker_record", [(200, "different-wheel"), (404, "candidate")])
def test_worker_record_mismatch_cannot_certify(
    monkeypatch: pytest.MonkeyPatch, status: int, worker_record: str
) -> None:
    import importlib

    # Given an installed worker reporting a different archive installation or missing proof.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    host = importlib.import_module("certify_upstream_host")
    monkeypatch.setattr(host, "request_text", lambda *args, **kwargs: (status, worker_record))
    # When checking same-version installations, then version equality cannot replace identity.
    with pytest.raises(RuntimeError, match="wheel RECORD differ"):
        host.verify_deep_worker_record(
            0,
            "offline-key",
            {
                "case_id": "deep-agents-quickstart",
                "installed_wheel_record_sha256": "candidate",
                "environment": {},
            },
        )


@pytest.mark.parametrize("worker_record", [None, "different-wheel"])
def test_unverified_worker_identity_cannot_write_host_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, worker_record: str | None
) -> None:
    from argparse import Namespace
    import importlib

    # Given successful comparisons without verified worker identity.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    host = importlib.import_module("certify_upstream_host")
    path = tmp_path / "host.json"
    # When publishing host evidence, then incomplete identity cannot become a pass.
    with pytest.raises(RuntimeError, match="lacks verified worker"):
        host.write_host_evidence(
            Namespace(example="official_deep_agents", evidence=path),
            {
                "outcome": "pass",
                "installed_wheel_record_sha256": "candidate",
                "environment": {"worker_wheel_record_sha256": worker_record},
            },
        )
    assert not path.exists()
