"""Exercise the local Makefile contract without provisioning infrastructure."""

from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def test_doctor_fails_without_hatch_and_does_not_install(tmp_path: Path) -> None:
    # Given: a checkout with no bootstrapped environment.
    (tmp_path / "Makefile").write_bytes((ROOT / "Makefile").read_bytes())
    # When: read-only diagnostics run with a missing Hatch executable.
    result = subprocess.run(
        ["make", "doctor", "HATCH=/missing/hatch"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    # Then: missing test/check prerequisites cannot report success or create an environment.
    assert result.returncode != 0
    assert not (tmp_path / ".venv").exists()


def test_routine_commands_do_not_bootstrap_or_duplicate_typechecking() -> None:
    # Given: Make's execution plan for the quality gate.
    result = subprocess.run(
        ["make", "-n", "check"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    # When: inspecting the commands that will run.
    commands = result.stdout
    # Then: setup is explicit and typechecking is scheduled once.
    assert "install --upgrade pip" not in commands
    assert "install hatch" not in commands
    assert commands.count("run typecheck") == 1
    assert 'lint = "hatch run style && hatch run typecheck"' not in (
        ROOT / "pyproject.toml"
    ).read_text(encoding="utf-8")


def test_bootstrap_targets_the_local_environment_with_uv() -> None:
    result = subprocess.run(
        ["make", "-n", "bootstrap", "PYTHON=python3", "UV=uv", "VENV_DIR=.venv"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    # Then: Hatch is installed with uv into the local virtual environment; exact
    # flags and quoting stay free to change.
    assert re.search(r'"?uv"? venv\b.*\.venv', result.stdout)
    assert re.search(r'"?uv"? pip install\b.*\.venv/bin/python.*\bhatch\b', result.stdout)


def test_install_bootstraps_local_hatch_once_and_preserves_override(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_bytes((ROOT / "Makefile").read_bytes())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> installs\n'
        'case "$1" in\n'
        '  venv) for last; do :; done; /bin/mkdir -p "$last/bin" ;;\n'
        "  pip) printf '#!/bin/sh\\nexit 0\\n' > .venv/bin/hatch; "
        "/bin/chmod +x .venv/bin/hatch ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    make = shutil.which("make") or "make"
    env = {"PATH": str(bin_dir), "CI": "true"}
    for _ in range(2):
        result = subprocess.run(
            [make, "install"], cwd=tmp_path, env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
    create, install = (tmp_path / "installs").read_text(encoding="utf-8").splitlines()
    assert create.startswith("venv --no-python-downloads")
    assert "pip install" in install and "--python .venv/bin/python hatch" in install

    # An explicit executable, including a CI-supplied PATH tool, is not replaced.
    override = tmp_path / "custom-hatch"
    override.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    override.chmod(0o755)
    (tmp_path / ".venv" / "bin" / "hatch").unlink()
    result = subprocess.run(
        [make, "install", f"HATCH={override}", "UV=missing-uv"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "installs").read_text(encoding="utf-8").splitlines() == [create, install]


def test_bootstrap_rejects_directory_as_hatch_without_mutating_checkout(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_bytes((ROOT / "Makefile").read_bytes())
    (tmp_path / ".venv" / "bin" / "hatch").mkdir(parents=True)
    before = sorted(tmp_path.rglob("*"))
    result = subprocess.run(
        ["make", "bootstrap", "UV=missing-uv"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "uv is required" in result.stderr
    assert sorted(tmp_path.rglob("*")) == before


def test_required_local_lanes_use_shared_junit_validator() -> None:
    # Given: each required local lane's execution plan.
    for target, area in (
        ("test-table", "table_store_integration"),
        ("test-cosmos", "test_cosmos_integration"),
        ("e2e-azure", "test_true_streaming_e2e"),
    ):
        # When: Make expands the target without running infrastructure.
        result = subprocess.run(
            ["make", "-n", target], cwd=ROOT, capture_output=True, text=True, check=True
        )
        # Then: pytest produces a fresh report consumed by the same fail-closed validator as CI.
        assert "mktemp" in result.stdout
        assert "--junitxml=" in result.stdout
        assert "tools/check_junit.py" in result.stdout
        assert area in result.stdout
