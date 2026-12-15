from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci-test.yml"


def _gate_program() -> str:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    match = re.search(r"python3 - <<'EVAL'\n(?P<body>.*?)\n\s+EVAL", workflow, re.DOTALL)
    assert match is not None
    lines = match.group("body").splitlines()
    indent = min(len(line) - len(line.lstrip()) for line in lines if line.strip())
    return "\n".join(line[indent:] for line in lines)


def _run_gate(
    *,
    full_required: str,
    docs_changed: str,
    results: dict[str, dict[str, str]],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", "-c", _gate_program()],
        env={
            "FULL_REQUIRED": full_required,
            "DOCS_CHANGED": docs_changed,
            "RESULTS": json.dumps(results),
        },
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("value", ["", "yes", "TRUE"])
def test_gate_rejects_invalid_classifier_outputs(value: str) -> None:
    result = _run_gate(
        full_required=value,
        docs_changed="true",
        results={"changes": {"result": "success"}, "docs-check": {"result": "success"}},
    )

    assert result.returncode != 0


def test_gate_rejects_impossible_classifier_outputs() -> None:
    result = _run_gate(
        full_required="false",
        docs_changed="false",
        results={"changes": {"result": "success"}, "docs-check": {"result": "skipped"}},
    )

    assert result.returncode != 0


@pytest.mark.parametrize("unexpected_result", ["failure", "skipped"])
def test_gate_rejects_unknown_unsuccessful_jobs(unexpected_result: str) -> None:
    result = _run_gate(
        full_required="true",
        docs_changed="false",
        results={
            "changes": {"result": "success"},
            "docs-check": {"result": "skipped"},
            "future-job": {"result": unexpected_result},
        },
    )

    assert result.returncode != 0


def test_gate_requires_unknown_jobs_to_succeed_on_docs_only_changes() -> None:
    result = _run_gate(
        full_required="false",
        docs_changed="true",
        results={
            "changes": {"result": "success"},
            "docs-check": {"result": "success"},
            "future-job": {"result": "skipped"},
        },
    )

    assert result.returncode != 0


def test_compatibility_lanes_do_not_deselect_mocked_integration_tests() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")

    assert '-m "not e2e and not integration"' not in workflow


def test_dependency_cache_inputs_are_checked_out_first() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    jobs = re.split(r"^  [a-z][a-z0-9-]+:\n", workflow, flags=re.MULTILINE)[1:]

    for job in jobs:
        if "cache: pip" in job:
            assert job.index("actions/checkout@") < job.index("cache: pip")
            assert "cache-dependency-path:" in job
        if "astral-sh/setup-uv@" in job:
            assert (
                job.index("actions/checkout@")
                < job.index("actions/setup-python@")
                < job.index("astral-sh/setup-uv@")
            )
            assert "cache-dependency-glob: pyproject.toml" in job
            assert "require-checksums: true" in job
            assert re.search(r'version: "\d+\.\d+\.\d+"', job)
            assert 'uv pip install --system --python "$(command -v python)"' in job


def test_codecov_failure_is_visible_without_blocking_tests() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    upload = workflow.split("      - name: Upload coverage to Codecov\n", 1)[1]
    upload, report = upload.split("      - name: Report Codecov upload failure\n", 1)
    report = report.split("\n  minimum-dependencies:", 1)[0]
    preflight = workflow.split("      - name: Check Codecov upload eligibility\n", 1)[1]
    preflight = preflight.split("      - name: Upload coverage to Codecov\n", 1)[0]

    eligibility = "matrix.python-version == '3.11' && github.actor != 'dependabot[bot]'"
    assert f"if: {eligibility}" in preflight
    assert "id: codecov_preflight" in preflight
    assert "github.event.pull_request.head.repo.full_name != github.repository" in preflight
    assert "github.event.pull_request.head.repo.full_name == github.repository" in preflight
    assert "&& secrets.CODECOV_TOKEN || ''" in preflight
    assert workflow.index("- name: Verify coverage output") < workflow.index(
        "- name: Check Codecov upload eligibility"
    )
    assert (
        "if: steps.codecov_preflight.outcome == 'success' && "
        "steps.codecov_preflight.outputs.available == 'true'"
    ) in upload
    assert "id: codecov" in upload
    assert "continue-on-error: true" in upload
    assert "fail_ci_if_error: true" in upload
    assert "continue-on-error: true" in report
    assert (
        "if: steps.codecov_preflight.outcome == 'failure' || steps.codecov.outcome == 'failure'"
    ) in report


@pytest.mark.parametrize(
    "case",
    [
        ("false", "synthetic-token-not-a-credential", "true", ""),
        ("false", "", "false", "### Codecov upload skipped (token unavailable)"),
        (
            "true",
            "synthetic-token-not-a-credential",
            "false",
            "### Codecov upload skipped (fork PR)",
        ),
        ("true", "", "false", "### Codecov upload skipped (fork PR)"),
    ],
)
def test_codecov_preflight_gates_upload_without_exposing_token(
    tmp_path: Path, case: tuple[str, str, str, str]
) -> None:
    # Given the actual workflow preflight and isolated runner output files.
    is_fork, token, available, summary_heading = case
    preflight = CI_WORKFLOW.read_text(encoding="utf-8").split(
        "      - name: Check Codecov upload eligibility\n", 1
    )[1]
    preflight = preflight.split("      - name: Upload coverage to Codecov\n", 1)[0]
    program = preflight.split("        run: |\n", 1)[1]
    program = "\n".join(line[10:] for line in program.splitlines())
    output = tmp_path / "output"
    summary = tmp_path / "summary.md"
    summary.write_text("Existing summary\n")

    # When the runner checks fork status and token availability.
    result = subprocess.run(
        ["bash", "-e", "-c", program],
        env={
            "IS_FORK_PR": is_fork,
            "CODECOV_TOKEN": token,
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        capture_output=True,
        text=True,
        check=False,
    )

    # Then only eligible uploads proceed; skips append visible, credential-free evidence.
    assert result.returncode == 0
    assert output.read_text(encoding="utf-8") == f"available={available}\n"
    summary_text = summary.read_text(encoding="utf-8")
    if summary_heading:
        assert "::warning::" in result.stdout
        assert summary_text.startswith("Existing summary\n")
        assert summary_heading in summary_text
    else:
        assert result.stdout == ""
        assert summary_text == "Existing summary\n"
    if token:
        assert (
            token
            not in result.stdout + result.stderr + output.read_text(encoding="utf-8") + summary_text
        )


@pytest.mark.parametrize("summary_writable", [True, False])
def test_codecov_failure_report_emits_warning_without_blocking(
    tmp_path: Path, summary_writable: bool
) -> None:
    # Given the real reporter and a writable summary or an invalid summary destination.
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    report = workflow.split("      - name: Report Codecov upload failure\n", 1)[1]
    program = report.split("        run: |\n", 1)[1].split("\n  minimum-dependencies:", 1)[0]
    program = "\n".join(line[10:] for line in program.splitlines())
    summary = tmp_path / "summary.md"
    if summary_writable:
        summary.write_text("Existing summary\n")
    else:
        summary.mkdir()

    # When the runner reports a Codecov failure under its fail-fast shell.
    result = subprocess.run(
        ["bash", "-e", "-c", program],
        env={"GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )

    # Then the warning remains visible and summary I/O cannot fail the reporter.
    assert result.returncode == 0
    assert "::warning::" in result.stdout
    if summary_writable:
        assert summary.read_text(encoding="utf-8").startswith("Existing summary\n")
        assert len(summary.read_text(encoding="utf-8")) > len("Existing summary\n")
