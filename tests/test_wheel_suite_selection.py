from __future__ import annotations

from pathlib import Path
import subprocess
import sys


def test_wheel_config_collects_runtime_but_not_repository_tooling(tmp_path: Path) -> None:
    # Given runtime tests and repo-tooling tests with unavailable source-only imports.
    config = Path(__file__).resolve().parents[1] / "tools/wheel-tests.ini"
    (tmp_path / "test_app.py").write_text("def test_runtime():\n    assert True\n")
    for name in (
        "test_official_langgraph_basic_example.py",
        "test_official_langgraph_conversation_example.py",
        "test_upstream_certification.py",
        "test_example_install_certification.py",
        "test_shared_parity.py",
    ):
        (tmp_path / name).write_text("def test_example():\n    assert True\n")
    for name in (
        "test_audit_candidate.py",
        "test_candidate_inventory.py",
        "test_security_workflow_contract.py",
        "test_audit_exception_policy.py",
        "test_security_evidence.py",
        "test_bandit_scope.py",
        "test_release_notes.py",
        "test_release_notes_api.py",
        "test_release_notes_credits.py",
        "test_release_notes_references.py",
        "test_release_notes_safety.py",
        "test_release_notes_workflow.py",
        "test_release_audit.py",
    ):
        (tmp_path / name).write_text("raise RuntimeError('repository tooling collected')\n")
    # When collecting from an isolated directory with the installed-wheel configuration.
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-c", str(config), "--collect-only", str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    # Then the runtime test survives and source tooling is never imported.
    assert result.returncode == 0, result.stdout + result.stderr
    assert "6 tests collected" in result.stdout


def test_workflow_validator_tests_collect_without_repository_imports(tmp_path: Path) -> None:
    # Given the wheel configuration, which omits the repository from pythonpath.
    root = Path(__file__).resolve().parents[1]
    # When collecting the validator tests alone, without other modules seeding tools.
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            str(root / "tools/wheel-tests.ini"),
            "--import-mode=importlib",
            "-p",
            "no:cacheprovider",
            "--collect-only",
            str(root / "tests/test_table_integration_workflow.py"),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    # Then collection succeeds independently of full-suite import order.
    assert result.returncode == 0, result.stdout + result.stderr
