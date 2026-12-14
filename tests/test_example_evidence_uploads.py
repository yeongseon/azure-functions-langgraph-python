from __future__ import annotations

from pathlib import Path
import shlex
import subprocess

import pytest

yaml = pytest.importorskip("yaml")


@pytest.mark.parametrize("lane", ["published", "candidate"])
def test_ci_certification_steps_forward_arguments_through_make(lane: str) -> None:
    # Given the actual CI commands and the repository's certification targets.
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/ci-test.yml").read_text(encoding="utf-8"))
    job = "examples-published-onboarding" if lane == "published" else "examples-candidate-wheel"
    steps = [step for step in workflow["jobs"][job]["steps"] if "Compare" in step.get("name", "")]
    for step, dependencies in zip(steps, ("minimum", "current"), strict=True):
        command = step["run"]
        command = command[command.index("make certify-examples-") :]
        command = command.replace('"${wheels[0]}"', "candidate.whl")
        # When Make expands the same command without installing anything.
        result = subprocess.run(
            ["bash", "-c", command.replace("make ", "make --dry-run ", 1)],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        # Then all parity options reach the selected-interpreter invocation intact.
        invocation = next(line for line in result.stdout.splitlines() if "scripts/certify" in line)
        arguments = shlex.split(invocation)
        assert arguments[:3] == ["python", "scripts/certify_primary_examples.py", lane]
        assert arguments[arguments.index("--dependencies") + 1] == dependencies
        assert "--parity" in arguments
        assert "\\" not in arguments


@pytest.mark.parametrize("lane", ["published", "candidate"])
def test_failed_probe_uploads_only_reports_and_inventories_unless_cancelled(
    lane: str, tmp_path: Path
) -> None:
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github/workflows/ci-test.yml").read_text(
            encoding="utf-8"
        )
    )
    job = "examples-published-onboarding" if lane == "published" else "examples-candidate-wheel"
    upload = next(
        step
        for step in workflow["jobs"][job]["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    )
    root = f"/tmp/opencode/examples-{lane}"
    patterns = upload["with"]["path"].splitlines()
    reports = (
        f"{root}/parity-current/parity-summary.json",
        f"{root}/parity-current/official_langgraph_basic/parity.json",
        f"{root}/parity-minimum/official_langgraph_basic/installed-versions.txt",
        f"{root}/parity-minimum/official_langgraph_basic/wheel-identity.json",
        f"{root}/negative-resolution.txt",
        f"{root}/summary.json",
        f"{root}/official_langgraph_basic/fake-route-smoke.txt",
        f"{root}/official_langgraph_basic/real-model-construction.txt",
        f"{root}/official_langgraph_basic/dependency-constraints.txt",
        f"{root}/parity-minimum/negative-resolution.txt",
        f"{root}/parity-current/summary.json",
        f"{root}/parity-current/official_langgraph_basic/fake-route-smoke.txt",
        f"{root}/parity-current/official_langgraph_basic/real-model-construction.txt",
        f"{root}/parity-current/official_langgraph_basic/dependency-constraints.txt",
    )
    unwanted = (
        f"{root}/parity-current/official_langgraph_basic/venv/lib/package/parity.json",
        f"{root}/parity-current/official_langgraph_basic/venv/bin/python",
        f"{root}/negative-venv/bin/python",
        f"{root}/official_langgraph_basic/wheels/adapter.whl",
        f"{root}/official_langgraph_basic/venv/package/negative-resolution.txt",
    )

    for path in (*reports, *unwanted):
        fixture = tmp_path / Path(path).relative_to(root)
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.touch()
    selected = {
        str(path.relative_to(tmp_path))
        for pattern in patterns
        for path in tmp_path.glob(str(Path(pattern).relative_to(root)))
    }

    assert upload["if"] == "${{ !cancelled() }}"
    assert all(str(Path(path).relative_to(root)) in selected for path in reports)
    assert not any(str(Path(path).relative_to(root)) in selected for path in unwanted)
