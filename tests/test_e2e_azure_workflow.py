"""Regression tests for the real-Azure e2e certification workflow (#686).

``e2e-azure.yml`` is the Azure gate of every release, and pytest exiting 0 does not prove that its
tests ran: each e2e module skips itself when its input is unset. Both pytest runs of the workflow
must therefore be followed by ``tools/check_junit.py`` on the report they wrote, nothing may mask
that validator, and the certification must not be recorded without it. Both runs also print short
tracebacks, so that a failing run cannot print the streaming function key.
"""

from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import sys
from typing import Any, cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "e2e-azure.yml"
CHECK_JUNIT = ROOT / "tools" / "check_junit.py"
E2E_MODULES = {path.stem for path in (ROOT / "tests" / "e2e").glob("test_*.py")}

# What each job certifies: the 1.x job every e2e module, the 2.x job only the native routes (it
# deploys no second app and no streaming app, so any other module would skip there).
SELECTED = {
    "deploy_and_test": E2E_MODULES,
    "deploy_and_test_2x": {"test_langgraph_e2e"},
}


def _job(name: str, path: Path = WORKFLOW) -> dict[str, Any]:
    workflow = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    return cast(dict[str, Any], workflow["jobs"][name])


def _lines(step: dict[str, Any]) -> list[str]:
    """The commands of a step's ``run`` script: comments dropped, continuation lines joined."""
    script = step.get("run", "").replace("\\\n", " ")
    lines = (line.strip() for line in script.splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _e2e_step(job: str) -> tuple[int, dict[str, Any]]:
    steps = [
        (index, step)
        for index, step in enumerate(_job(job)["steps"])
        if any(line.startswith("pytest ") for line in _lines(step))
    ]
    assert len(steps) == 1
    return steps[0]


def _pytest_and_validator(job: str) -> tuple[list[str], list[str]]:
    """The words of the step's pytest command and of its tools/check_junit.py command."""
    lines = _lines(_e2e_step(job)[1])
    [pytest_line] = [line for line in lines if line.startswith("pytest ")]
    [validator_line] = [line for line in lines if line.startswith("python tools/check_junit.py ")]
    assert lines.index(pytest_line) < lines.index(validator_line)
    return shlex.split(pytest_line), shlex.split(validator_line)


@pytest.mark.parametrize(
    ("workflow", "job"),
    [
        *((WORKFLOW, job) for job in SELECTED),
        (WORKFLOW.with_name("e2e-azure-durable.yml"), "deploy_and_test"),
    ],
)
def test_core_tools_install_uses_npm_and_checks_the_binary(workflow: Path, job: str) -> None:
    [step] = [
        step
        for step in _job(job, workflow)["steps"]
        if step.get("name") == "Install Azure Functions Core Tools"
    ]

    assert _lines(step) == [
        "npm install --global azure-functions-core-tools@4 --unsafe-perm true",
        "func --version",
    ]


@pytest.mark.parametrize("job", SELECTED)
def test_validator_runs_after_pytest_on_the_report_pytest_wrote(job: str) -> None:
    pytest_run, validator = _pytest_and_validator(job)

    assert [word for word in pytest_run if word.startswith("--junitxml=")] == [
        f"--junitxml={validator[2]}"
    ]


@pytest.mark.parametrize(("job", "modules"), SELECTED.items())
def test_validator_expects_exactly_the_modules_the_job_selects(job: str, modules: set[str]) -> None:
    pytest_run, validator = _pytest_and_validator(job)

    paths = [ROOT / word for word in pytest_run if word.startswith("tests/")]
    selected = {m.stem for p in paths for m in (p.glob("test_*.py") if p.is_dir() else [p])}
    areas = validator[3:]
    assert areas[::2] == ["--area"] * (len(areas) // 2)
    assert {area.partition("=")[2] for area in areas[1::2]} == selected == modules
    # Nothing may narrow the selection after the validator's areas were chosen.
    assert not {"-k", "--deselect", "--ignore"} & set(pytest_run)


@pytest.mark.parametrize("job", SELECTED)
def test_nothing_masks_the_validator_or_records_certification_without_it(job: str) -> None:
    steps = _job(job)["steps"]
    index, step = _e2e_step(job)
    record = next(
        i for i, other in enumerate(steps) if "certification.json" in other.get("run", "")
    )

    assert index < record
    assert "continue-on-error" not in _job(job)
    assert not {"if", "continue-on-error", "shell"} & set(step)
    assert not {"if", "continue-on-error"} & set(steps[record])
    assert "||" not in step["run"]
    assert "set +e" not in step["run"]


@pytest.mark.parametrize("job", SELECTED)
def test_pytest_prints_short_tracebacks_so_the_function_key_stays_out_of_the_log(job: str) -> None:
    pytest_run, _ = _pytest_and_validator(job)

    # The default style prints the call arguments of urllib3's frames, request headers included.
    assert [word for word in pytest_run if word.startswith("--tb")] == ["--tb=short"]


@pytest.mark.parametrize(("job", "modules"), SELECTED.items())
def test_validator_accepts_a_report_that_covers_the_areas_the_job_passes(
    tmp_path: Path, job: str, modules: set[str]
) -> None:
    _, validator = _pytest_and_validator(job)
    cases = "".join(
        f'<testcase classname="tests.e2e.{module}" name="test_a"/>' for module in sorted(modules)
    )
    report = tmp_path / "e2e-results.xml"
    report.write_text(
        f'<testsuite tests="{len(modules)}" failures="0" errors="0" skipped="0">{cases}</testsuite>'
    )

    result = subprocess.run(
        [sys.executable, str(CHECK_JUNIT), str(report), *validator[3:]],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_topology_lane_is_opt_in_for_both_entrypoints_and_absent_from_publish() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for event in ("workflow_dispatch", "workflow_call"):
        assert workflow[True][event]["inputs"]["certify_topology"] == {
            "description": (
                "Also run the opt-in deployed topology refusal smoke on one Y1 app "
                "(not a publish gate)."
            ),
            "required": False,
            "default": False,
            "type": "boolean",
        }
    job = _job("deploy_and_test_topology")
    assert job["if"] == "${{ inputs.certify_topology }}"
    assert job["environment"] == "azure-e2e"
    assert "permissions" not in job
    assert "continue-on-error" not in job
    publish = yaml.safe_load((WORKFLOW.parent / "publish.yml").read_text(encoding="utf-8"))
    assert "certify_topology" not in publish["jobs"]["azure-e2e"].get("with", {})


def test_topology_tests_and_junit_are_isolated_from_gate_selection() -> None:
    pytest_run, validator = _pytest_and_validator("deploy_and_test_topology")
    assert [word for word in pytest_run if word.startswith("tests/")] == ["tests/e2e_topology"]
    assert pytest_run[pytest_run.index("-m") + 1] == "e2e_topology"
    assert "--junitxml=cert-topology/$PHASE.xml" in pytest_run
    assert validator[2] == "cert-topology/$PHASE.xml"
    assert validator[3:] == ["--area", "deployed topology=test_topology_azure"]
    assert "--tb=short" in pytest_run
    _, step = _e2e_step("deploy_and_test_topology")
    assert not {"if", "continue-on-error"} & set(step)
    assert "||" not in step["run"]
    assert "set +e" not in step["run"]
    phases = "for PHASE in safe lock recovered-lock store recovered-store checkpointer "
    assert phases in step["run"]
    assert "recovered-checkpointer warnings; do" in step["run"]
    for gate in SELECTED:
        assert "e2e_topology" not in _e2e_step(gate)[1]["run"]


def test_topology_cleanup_waits_even_when_optional_job_is_skipped() -> None:
    cleanup = _job("cleanup")
    assert "deploy_and_test_topology" in cleanup["needs"]
    assert cleanup["if"] == "always()"
    [step] = [s for s in cleanup["steps"] if s.get("name") == "Delete topology Resource Group"]
    assert "${{ needs.deploy_and_test_topology.outputs.resource_group }}" in step["run"]
    assert 'if [ -n "$RG_TOPOLOGY" ]; then' in step["run"]
    assert 'az group delete --name "$RG_TOPOLOGY" --yes --no-wait' in step["run"]


def test_topology_deploys_only_its_candidate_payload_without_new_identity() -> None:
    job = _job("deploy_and_test_topology")
    steps = job["steps"]
    [deploy] = [s for s in steps if s.get("name") == "Deploy one Y1 app (Bicep)"]
    assert "infra/main.bicep" in deploy["run"]
    assert "enableAppInsights=false" in deploy["run"]
    assert "functionAppNameB" not in deploy["run"]
    assert "streamingFunctionAppName" not in deploy["run"]
    [publish] = [s for s in steps if s.get("name") == "Publish topology function app"]
    assert publish["working-directory"] == "examples/e2e_topology_app"
    [bundle] = [s for s in steps if "Bundle candidate wheel" in s.get("name", "")]
    assert "python -m build --wheel" in bundle["run"]
    assert "[azure-blob,azure-table]" in bundle["run"]
    assert "examples/e2e_app/" not in bundle["run"]
    [login] = [s for s in steps if s.get("name") == "Azure login (OIDC)"]
    assert login == next(s for s in _job("deploy_and_test")["steps"] if s == login)


def test_topology_core_tools_matches_existing_install() -> None:
    def install(job: str) -> dict[str, Any]:
        step: dict[str, Any] = next(
            s for s in _job(job)["steps"] if s.get("name") == "Install Azure Functions Core Tools"
        )
        return step

    assert install("deploy_and_test_topology") == install("deploy_and_test")
