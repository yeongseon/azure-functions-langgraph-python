from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path
import runpy
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
@pytest.mark.parametrize("symlink", [False, True])
def test_nonregular_evidence_is_usage_error_without_deletion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str, symlink: bool
) -> None:
    # Given an output naming a FIFO or a self-referential symlink.
    path = tmp_path / "special"
    if symlink:
        path.symlink_to(path)
    else:
        os.mkfifo(path)
    monkeypatch.setattr(
        sys, "argv", [runner, "official_langchain_agent", "--parity", "--evidence", str(path)]
    )
    # When parsing the output, then no special entry is removed or traversed.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    assert failure.value.code == 2
    assert path.lstat()


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
def test_repeated_evidence_invalidates_only_selected_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str
) -> None:
    # Given two reports, of which only the last is selected, and a missing runtime.
    overridden = tmp_path / "unrelated.json"
    selected = tmp_path / "selected.json"
    overridden.write_text("unrelated report")
    selected.write_text('{"outcome":"pass"}')
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    monkeypatch.delitem(sys.modules, "certify_upstream_examples", raising=False)
    monkeypatch.setitem(sys.modules, "azure.functions", None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            runner,
            "official_langchain_agent",
            "--parity",
            "--evidence",
            str(overridden),
            "--evidence",
            str(selected),
        ],
    )
    # When a valid invocation fails while importing its runtime.
    with pytest.raises(ModuleNotFoundError):
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    # Then only the output of this invocation is invalidated.
    assert overridden.read_text(encoding="utf-8") == "unrelated report"
    assert not selected.exists()


@pytest.mark.parametrize("options", [["--evidence"], ["--evidence", "--parity"]])
def test_handler_missing_evidence_value_is_usage_error_without_deletion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, options: list[str]
) -> None:
    # Given a file named like a flag and a malformed evidence option.
    path = tmp_path / "--parity"
    path.write_text("unrelated report")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["certify_upstream_examples.py", "official_langchain_agent", *options]
    )
    # When parsing the CLI, then it exits normally as a usage error without I/O.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_examples.py"), run_name="__main__")
    assert failure.value.code == 2
    assert path.read_text(encoding="utf-8") == "unrelated report"


def test_invalid_port_with_repeated_evidence_preserves_every_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Given overridden and selected reports, but a port that cannot parse.
    paths = [tmp_path / "unrelated.json", tmp_path / "selected.json"]
    for path in paths:
        path.write_text("previous report")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "certify_upstream_host.py",
            "official_langchain_agent",
            "--parity",
            "--evidence",
            str(paths[0]),
            "--evidence",
            str(paths[1]),
            "--host-port",
            "bad",
        ],
    )
    # When parsing fails, then neither supplied path has been touched.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_host.py"), run_name="__main__")
    assert failure.value.code == 2
    assert [path.read_text(encoding="utf-8") for path in paths] == [
        "previous report",
        "previous report",
    ]


@pytest.mark.parametrize("runner", ["certify_upstream_examples.py", "certify_upstream_host.py"])
@pytest.mark.parametrize(
    "value", ["", "report.json/", "report.json/.", ".", "--parity", "report.json/child", "x" * 256]
)
def test_invalid_evidence_path_is_usage_error_without_deletion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, runner: str, value: str
) -> None:
    # Given a report that directory-form normalization must not select for deletion.
    path = tmp_path / "report.json"
    path.write_text("previous report")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys, "argv", [runner, "official_langchain_agent", "--parity", f"--evidence={value}"]
    )
    # When parsing an invalid output, then it exits with usage status and preserves reports.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts" / runner), run_name="__main__")
    assert failure.value.code == 2
    assert path.read_text(encoding="utf-8") == "previous report"


def test_host_cleanup_failure_cannot_publish_passing_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from argparse import Namespace
    from contextlib import contextmanager, nullcontext
    import importlib
    from unittest.mock import MagicMock, Mock

    # Given successful host observations but a failing temporary-storage cleanup.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    host = importlib.import_module("certify_upstream_host")
    output = tmp_path / "host.json"
    temporary = tmp_path / "temporary"
    temporary.mkdir()

    @contextmanager
    def failed_cleanup(*, prefix: str) -> Iterator[str]:
        yield str(temporary)
        raise OSError("cleanup failed")

    monkeypatch.setattr(host.tempfile, "TemporaryDirectory", failed_cleanup)
    monkeypatch.setattr(host, "executable", lambda name: sys.executable)
    monkeypatch.setattr(host.socket, "socket", MagicMock())
    monkeypatch.setattr(host, "child", lambda *args: nullcontext(Mock(poll=lambda: None)))
    monkeypatch.setattr(host, "request", lambda *args: (200, {}))
    monkeypatch.setattr(host, "verify_calls", lambda *args: {"outcome": "pass"})
    monkeypatch.setattr(host, "_run", lambda *args: "test-version")
    args = Namespace(
        example="official_langgraph_basic",
        evidence=output,
        parity=False,
        true_streaming=False,
        host_port=0,
        storage_port=0,
    )
    # When cleanup fails after successful observations, then no pass report is published.
    with pytest.raises(OSError, match="cleanup failed"):
        host.run(args)
    assert not output.exists()


@pytest.mark.parametrize(
    "option,value",
    [
        ("--host-port", "65536"),
        ("--host-port", "-1"),
        ("--storage-port", "65534"),
        ("--host-port", "0"),
        ("--storage-port", "0"),
    ],
)
def test_out_of_range_port_preserves_previous_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, option: str, value: str
) -> None:
    # Given an old report and a port range that cannot be bound.
    path = tmp_path / "host.json"
    path.write_text("previous report")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "certify_upstream_host.py",
            "official_langchain_agent",
            "--parity",
            "--evidence",
            str(path),
            option,
            value,
        ],
    )
    # When parsing invalid ports, then the invocation never touches its output.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_host.py"), run_name="__main__")
    assert failure.value.code == 2
    assert path.read_text(encoding="utf-8") == "previous report"


@pytest.mark.parametrize(
    "example,options",
    [
        ("official_langgraph_basic", ["--evidence", "out.json"]),
        ("official_langgraph_functional", []),
        ("official_langgraph_conversation", ["--parity", "--evidence", "out.json"]),
    ],
)
def test_unsupported_handler_mode_is_usage_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, example: str, options: list[str]
) -> None:
    # Given an existing output and a mode without a matching probe.
    path = tmp_path / "out.json"
    path.write_text("previous report")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["certify_upstream_examples.py", example, *options])
    # When parsing the mode, then it cannot succeed or dispatch to a different scenario.
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(ROOT / "scripts/certify_upstream_examples.py"), run_name="__main__")
    assert failure.value.code == 2
    assert path.read_text(encoding="utf-8") == "previous report"
