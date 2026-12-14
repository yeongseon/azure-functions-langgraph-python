"""Regression tests for the required Azurite and Cosmos integration lanes.

``tools/check_junit.py`` is the single JUnit validator behind both workflows. These tests run it
with the ``--area`` arguments exactly as each workflow passes them, and check that each workflow
is wired to validate the report its own pytest run wrote, and to upload it even when the lane
fails. The Azurite lane only gates a pull request that changes a path of its filter, so they also
check that the filter covers every module that uses the store run lock (#832).
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Any, cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TABLE_WORKFLOW = ROOT / ".github" / "workflows" / "ci-table-integration.yml"
COSMOS_WORKFLOW = ROOT / ".github" / "workflows" / "ci-cosmos-integration.yml"
CHECK_JUNIT = ROOT / "tools" / "check_junit.py"
SOURCE = ROOT / "src" / "azure_functions_langgraph"
_spec = importlib.util.spec_from_file_location("check_junit_tool", CHECK_JUNIT)
assert _spec and _spec.loader
check_junit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_junit)

# The ThreadStore methods that take, renew, release and reclaim the run lock of a thread. Real
# Table behavior of these is only exercised by the Azurite lane, so the modules that use them
# have to be in the lane's path filter.
RUN_LOCK_METHODS = frozenset(
    {
        "try_acquire_run_lock",
        "release_run_lock",
        "release_run_lock_outcome",
        "renew_run_lock",
        "reset_stale_locks",
    }
)
GLOB_CHARACTERS = frozenset("*?[]!+")


def _workflow(path: Path) -> dict[Any, Any]:
    # PyYAML follows YAML 1.1, so the workflow's `on:` key loads as the boolean True.
    return cast(dict[Any, Any], yaml.safe_load(path.read_text(encoding="utf-8")))


def _step(workflow: Path, key: str, marker: str) -> dict[str, Any]:
    """The one step of the workflow whose ``key`` (``run`` or ``uses``) contains ``marker``."""
    steps = [
        step
        for job in _workflow(workflow)["jobs"].values()
        for step in job["steps"]
        if marker in step.get(key, "")
    ]
    assert len(steps) == 1
    return cast(dict[str, Any], steps[0])


def _validation_step(workflow: Path) -> dict[str, Any]:
    return _step(workflow, "run", "tools/check_junit.py")


def _validator_arguments(workflow: Path) -> list[str]:
    """The arguments the workflow passes to tools/check_junit.py: the report, then the areas."""
    script = _validation_step(workflow)["run"].replace("\\\n", " ")
    command = next(line for line in script.splitlines() if "tools/check_junit.py" in line)
    words = shlex.split(command)
    return words[words.index("tools/check_junit.py") + 1 :]


def _check_junit(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECK_JUNIT), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def _validate_junit(
    report: Path, workflow: Path = TABLE_WORKFLOW
) -> subprocess.CompletedProcess[str]:
    _, *areas = _validator_arguments(workflow)
    return _check_junit(str(report), *areas)


def test_table_workflow_covers_all_service_integration_inputs() -> None:
    workflow = TABLE_WORKFLOW.read_text(encoding="utf-8")

    for required_path in (
        '"src/azure_functions_langgraph/locks/**"',
        '"src/azure_functions_langgraph/app.py"',
        '"tests/integration/**"',
        '"tests/storage_service.py"',
        '"tests/test_production_persistent_agent_example.py"',
    ):
        assert required_path in workflow

    assert workflow.count('"tests/storage_service.py"') == 2


def test_table_workflow_requires_azurite_tests_and_accepts_new_sdk_versions() -> None:
    workflow = TABLE_WORKFLOW.read_text(encoding="utf-8")

    assert "--skipApiVersionCheck" in workflow
    assert "AZURITE_REQUIRED: true" in workflow
    assert "--strict-markers" in workflow


def test_junit_validator_accepts_complete_no_skip_report(tmp_path: Path) -> None:
    report = tmp_path / "results.xml"
    report.write_text(
        """<testsuites tests="3" failures="0" errors="0" skipped="0">
        <testsuite tests="3" failures="0" errors="0" skipped="0">
          <testcase classname="tests.integration.test_table_store_integration" />
          <testcase classname="tests.integration.test_checkpoint_conformance" />
          <testcase classname="tests.test_production_persistent_agent_example" />
        </testsuite>
        </testsuites>"""
    )

    result = _validate_junit(report)

    assert result.returncode == 0, result.stderr


def test_junit_validator_accepts_pytest_child_suite_totals(tmp_path: Path) -> None:
    report = tmp_path / "results.xml"
    report.write_text(
        """<testsuites>
        <testsuite tests="3" failures="0" errors="0" skipped="0">
          <testcase classname="tests.integration.test_table_store_integration" />
          <testcase classname="tests.integration.test_checkpoint_conformance" />
          <testcase classname="tests.test_production_persistent_agent_example" />
        </testsuite>
        </testsuites>"""
    )

    result = _validate_junit(report)

    assert result.returncode == 0, result.stderr


def test_junit_validator_rejects_declared_test_count_mismatch(tmp_path: Path) -> None:
    report = tmp_path / "results.xml"
    report.write_text(
        """<testsuite tests="99" failures="0" errors="0" skipped="0">
        <testcase classname="tests.integration.test_table_store_integration" />
        <testcase classname="tests.integration.test_checkpoint_conformance" />
        <testcase classname="tests.test_production_persistent_agent_example" />
        </testsuite>"""
    )

    result = _validate_junit(report)

    assert result.returncode != 0
    assert "JUnit testsuite test count does not match testcase descendants" in result.stderr


def test_junit_validator_counts_nested_suite_cases_once(tmp_path: Path) -> None:
    report = tmp_path / "results.xml"
    report.write_text(
        """<testsuites>
        <testsuite tests="3" failures="0" errors="0" skipped="0">
          <testsuite tests="3" failures="0" errors="0" skipped="0">
            <testcase classname="tests.integration.test_table_store_integration" />
            <testcase classname="tests.integration.test_checkpoint_conformance" />
            <testcase classname="tests.test_production_persistent_agent_example" />
          </testsuite>
        </testsuite>
        </testsuites>"""
    )

    result = _validate_junit(report)

    assert result.returncode == 0, result.stderr
    assert "Validated 3 no-skip integration tests" in result.stdout


@pytest.mark.parametrize(
    ("xml", "expected_error"),
    [
        (
            """<testsuites><testsuite tests="0" failures="0" errors="0" skipped="0" />
            </testsuites>""",
            "{'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}",
        ),
        (
            """<testsuites><testsuite tests="1" failures="1" errors="0" skipped="0">
            <testcase classname="tests.integration.test_table_store_integration">
              <failure />
            </testcase>
            </testsuite></testsuites>""",
            "{'tests': 1, 'failures': 1, 'errors': 0, 'skipped': 0}",
        ),
        (
            """<testsuites><testsuite tests="1" failures="0" errors="1" skipped="0">
            <testcase classname="tests.integration.test_table_store_integration">
              <error />
            </testcase>
            </testsuite></testsuites>""",
            "{'tests': 1, 'failures': 0, 'errors': 1, 'skipped': 0}",
        ),
        (
            """<testsuites><testsuite tests="1" failures="0" errors="0" skipped="1">
            <testcase classname="tests.integration.test_table_store_integration">
              <skipped />
            </testcase>
            </testsuite></testsuites>""",
            "{'tests': 1, 'failures': 0, 'errors': 0, 'skipped': 1}",
        ),
        (
            """<testsuites><testsuite tests="2" failures="0" errors="0" skipped="0">
            <testcase classname="tests.integration.test_table_store_integration" />
            <testcase classname="tests.integration.test_checkpoint_conformance" />
            </testsuite></testsuites>""",
            "missing expected integration areas: ['production persistent agent']",
        ),
        (
            """<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0">
            <testcase classname="tests.integration.test_table_store_integration">
              <failure>boom</failure>
            </testcase>
            <testcase classname="tests.integration.test_checkpoint_conformance" />
            <testcase classname="tests.test_production_persistent_agent_example" />
            </testsuite></testsuites>""",
            "JUnit summary does not match testcase outcomes",
        ),
        (
            """<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0">
            <testcase classname="tests.integration.test_table_store_integration">
              <skipped />
            </testcase>
            <testcase classname="tests.integration.test_checkpoint_conformance" />
            <testcase classname="tests.test_production_persistent_agent_example" />
            </testsuite></testsuites>""",
            "JUnit summary does not match testcase outcomes",
        ),
    ],
)
def test_junit_validator_rejects_invalid_or_incomplete_reports(
    tmp_path: Path,
    xml: str,
    expected_error: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = tmp_path / "results.xml"
    report.write_text(xml)

    _, *areas = _validator_arguments(TABLE_WORKFLOW)
    result = check_junit.main([str(report), *areas])

    assert result == 1
    assert expected_error in capsys.readouterr().err


def test_junit_cli_rejects_malformed_xml(tmp_path: Path) -> None:
    report = tmp_path / "results.xml"
    report.write_text("<not-closed")

    result = _validate_junit(report)

    assert result.returncode == 1
    assert "ParseError" in result.stderr


def test_junit_validator_rejects_missing_report(tmp_path: Path) -> None:
    result = _validate_junit(tmp_path / "missing.xml")

    assert result.returncode != 0


COSMOS_CLASS = "tests.integration.test_cosmos_integration"


def _suite(classname: str, outcome: str = "", *, count: int = 6, **declared: int) -> str:
    """A pytest-shaped JUnit report of ``count`` identical testcases.

    The suite counters default to "everything passed", so a test states only what it forges.
    """
    counters = {"tests": count, "failures": 0, "errors": 0, "skipped": 0, **declared}
    attributes = " ".join(f'{name}="{value}"' for name, value in counters.items())
    cases = "".join(
        f'<testcase classname="{classname}" name="test_{number}">{outcome}</testcase>'
        for number in range(count)
    )
    return f"<testsuites><testsuite {attributes}>{cases}</testsuite></testsuites>"


def test_cosmos_lane_accepts_a_report_where_every_cosmos_test_passed(tmp_path: Path) -> None:
    report = tmp_path / "results.xml"
    report.write_text(_suite(COSMOS_CLASS))

    result = _validate_junit(report, COSMOS_WORKFLOW)

    assert result.returncode == 0, result.stderr
    assert "Validated 6 no-skip integration tests" in result.stdout


@pytest.mark.parametrize(
    ("xml", "expected_error"),
    [
        pytest.param(
            _suite(COSMOS_CLASS, '<skipped message="emulator unavailable"/>', skipped=6),
            "{'tests': 6, 'failures': 0, 'errors': 0, 'skipped': 6}",
            id="every-test-skipped",
        ),
        pytest.param(
            _suite(COSMOS_CLASS, '<skipped message="emulator unavailable"/>'),
            "JUnit summary does not match testcase outcomes: counter=skipped, reported=0, actual=6",
            id="skips-hidden-by-forged-counter",
        ),
        pytest.param(
            _suite(COSMOS_CLASS, '<error message="emulator unavailable"/>', errors=6),
            "{'tests': 6, 'failures': 0, 'errors': 6, 'skipped': 0}",
            id="fixture-errors",
        ),
        pytest.param(
            _suite(COSMOS_CLASS, count=0),
            "no tests ran: {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}",
            id="zero-tests",
        ),
        pytest.param(
            _suite("tests.integration.test_table_store_integration"),
            "missing expected integration areas: ['Cosmos integration']",
            id="cosmos-tests-not-collected",
        ),
    ],
)
def test_cosmos_lane_rejects_reports_that_do_not_prove_the_tests_ran(
    tmp_path: Path, xml: str, expected_error: str, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "results.xml"
    report.write_text(xml)

    _, *areas = _validator_arguments(COSMOS_WORKFLOW)
    result = check_junit.main([str(report), *areas])

    assert result == 1
    assert expected_error in capsys.readouterr().err


@pytest.mark.parametrize(
    "area_arguments",
    [
        pytest.param([], id="no-area"),
        pytest.param(["--area", ""], id="empty-spec"),
        pytest.param(["--area", COSMOS_CLASS], id="bare-marker-without-name"),
        pytest.param(["--area", f"={COSMOS_CLASS}"], id="blank-name"),
        pytest.param(["--area", "Cosmos="], id="blank-marker"),
    ],
)
def test_check_junit_refuses_to_run_without_a_usable_area(
    tmp_path: Path, area_arguments: list[str]
) -> None:
    report = tmp_path / "results.xml"
    report.write_text(_suite(COSMOS_CLASS))

    result = _check_junit(str(report), *area_arguments)

    assert result.returncode == 2
    assert "--area" in result.stderr


@pytest.mark.parametrize(
    "markers", [("not_collected", COSMOS_CLASS), (COSMOS_CLASS, "not_collected")]
)
def test_check_junit_enforces_every_area_when_a_name_repeats(
    tmp_path: Path, markers: tuple[str, str]
) -> None:
    report = tmp_path / "results.xml"
    report.write_text(_suite(COSMOS_CLASS))
    areas = [argument for marker in markers for argument in ("--area", f"Cosmos={marker}")]

    result = _check_junit(str(report), *areas)

    assert result.returncode == 1
    assert "missing expected integration areas: ['Cosmos']" in result.stderr


@pytest.mark.parametrize(
    "counters",
    [
        pytest.param('failures="0" errors="0" skipped="0"', id="missing-tests"),
        pytest.param('tests="many" failures="0" errors="0" skipped="0"', id="non-integer-tests"),
        pytest.param('tests="1" failures="0" errors="0"', id="missing-skipped"),
        pytest.param('tests="1" failures="zero" errors="0" skipped="0"', id="non-integer-failures"),
    ],
)
def test_check_junit_fails_closed_on_a_missing_or_non_integer_counter(
    tmp_path: Path, counters: str, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "results.xml"
    report.write_text(f'<testsuite {counters}><testcase classname="{COSMOS_CLASS}"/></testsuite>')

    result = check_junit.main([str(report), "--area", f"Cosmos={COSMOS_CLASS}"])

    assert result == 1
    assert "invalid or unreadable JUnit report:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("workflow", "required_env", "markers"),
    [
        pytest.param(
            TABLE_WORKFLOW,
            "AZURITE_REQUIRED",
            {"table_store_integration", "checkpoint_conformance", "production_persistent_agent"},
            id="table",
        ),
        pytest.param(COSMOS_WORKFLOW, "COSMOS_REQUIRED", {"test_cosmos_integration"}, id="cosmos"),
    ],
)
def test_required_lane_validates_the_report_its_pytest_run_wrote(
    workflow: Path, required_env: str, markers: set[str]
) -> None:
    step = _validation_step(workflow)
    report, *areas = _validator_arguments(workflow)

    assert f"--junitxml={report}" in step["run"]
    assert step["run"].index("pytest") < step["run"].index("tools/check_junit.py")
    upload = _step(workflow, "uses", "actions/upload-artifact@")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == report
    assert step["env"][required_env] is True
    assert set(areas[::2]) == {"--area"}
    assert {area.partition("=")[2] for area in areas[1::2]} == markers
    assert "<<" not in step["run"]
    jobs = _workflow(workflow)["jobs"].values()
    assert not [
        item for job in jobs for item in (job, *job["steps"]) if "continue-on-error" in item
    ]


def test_cosmos_lane_stays_nightly_and_non_gating() -> None:
    workflow = _workflow(COSMOS_WORKFLOW)
    triggers = workflow[True] if True in workflow else workflow["on"]

    assert set(triggers) == {"schedule", "workflow_dispatch"}


def test_table_workflow_reruns_when_the_validator_changes() -> None:
    assert TABLE_WORKFLOW.read_text(encoding="utf-8").count('"tools/check_junit.py"') == 2


LANE_EVENTS = ["pull_request", "push"]
KNOWN_RUN_LOCK_MODULES = {
    "src/azure_functions_langgraph/platform/_runs.py",
    "src/azure_functions_langgraph/platform/_store_renewal.py",
    "src/azure_functions_langgraph/platform/_threads.py",
    "src/azure_functions_langgraph/platform/stores.py",
    "src/azure_functions_langgraph/stores/azure_table.py",
}


def _lane_paths(event: str) -> list[str]:
    workflow = _workflow(TABLE_WORKFLOW)
    triggers = workflow[True] if True in workflow else workflow["on"]
    return cast(list[str], triggers[event]["paths"])


def _plain_path(pattern: str) -> tuple[str, bool]:
    """The path a lane filter entry names, and whether it is a directory (``dir/**``).

    Any other glob is refused instead of guessed at: coverage judged with a wrong model would be
    worse than no check.
    """
    is_directory = pattern.endswith("/**")
    path = pattern.removesuffix("/**") if is_directory else pattern
    assert not GLOB_CHARACTERS & set(path), f"{pattern!r} uses a glob this test does not model"
    return path, is_directory


def _covers(pattern: str, path: str) -> bool:
    entry, is_directory = _plain_path(pattern)
    return path.startswith(f"{entry}/") if is_directory else path == entry


def _uses_run_lock(source: str) -> bool:
    """Whether a module defines, calls or looks up (``getattr(store, "...")``) a run-lock method.

    A docstring or a comment that only mentions one is not a use.
    """
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in RUN_LOCK_METHODS:
            return True
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
            node.name in RUN_LOCK_METHODS
        ):
            return True
        if isinstance(node, ast.Constant) and node.value in RUN_LOCK_METHODS:
            return True
    return False


def _run_lock_modules() -> set[str]:
    return {
        path.relative_to(ROOT).as_posix()
        for path in SOURCE.rglob("*.py")
        if _uses_run_lock(path.read_text(encoding="utf-8"))
    }


LANE_TEST_MODULES = (
    "tests/integration/test_table_store_integration.py",
    "tests/integration/test_checkpoint_conformance.py",
    "tests/test_production_persistent_agent_example.py",
)
# Source modules the real-Table cases depend on without touching the run lock (#841).
LANE_SOURCE_DEPENDENCIES = ("src/azure_functions_langgraph/platform/_common.py",)


def _tests_imports(source: str) -> set[str]:
    """Dotted ``tests.*`` module names a module imports (``from tests import x`` included)."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "tests" or node.module.startswith("tests."):
                names.add(node.module)
                names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(a.name for a in node.names if a.name.startswith("tests."))
    return names


def _implicit_modules(module: str, root: Path) -> list[str]:
    """``__init__.py`` / ``conftest.py`` files pytest loads for a test module, if they exist."""
    implicit: list[str] = []
    parts = Path(module).parent.parts
    for depth in range(1, len(parts) + 1):
        directory = Path(*parts[:depth])
        for name in ("__init__.py", "conftest.py"):
            candidate = directory / name
            if (root / candidate).is_file():
                implicit.append(candidate.as_posix())
    return implicit


def _lane_test_closure(root: Path = ROOT, modules: tuple[str, ...] = LANE_TEST_MODULES) -> set[str]:
    """Every test file the lane's test modules import, directly or not, plus the lane modules.

    The ``__init__.py`` and ``conftest.py`` files pytest loads implicitly for these modules are
    traversed like any other module, so a helper only they import is included too.
    """
    pending = list(modules)
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        pending.extend(_implicit_modules(current, root))
        for name in _tests_imports((root / current).read_text(encoding="utf-8")):
            candidate = root / (name.replace(".", "/") + ".py")
            if candidate.is_file():
                pending.append(candidate.relative_to(root).as_posix())
    return seen


def test_the_closure_follows_helpers_only_a_conftest_imports(tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")
    (tests / "conftest.py").write_text("from tests.fixture_helper import make\n")
    (tests / "fixture_helper.py").write_text("from tests.deep_helper import deep\n")
    (tests / "deep_helper.py").write_text("")
    (tests / "test_lane.py").write_text("")

    assert _lane_test_closure(tmp_path, ("tests/test_lane.py",)) == {
        "tests/__init__.py",
        "tests/conftest.py",
        "tests/fixture_helper.py",
        "tests/deep_helper.py",
        "tests/test_lane.py",
    }


def test_the_scan_finds_the_modules_known_to_use_the_run_lock() -> None:
    assert _run_lock_modules() >= KNOWN_RUN_LOCK_MODULES


@pytest.mark.parametrize("event", LANE_EVENTS)
def test_the_lane_filter_covers_every_module_that_uses_the_store_run_lock(event: str) -> None:
    entries = _lane_paths(event)

    uncovered = sorted(
        module
        for module in _run_lock_modules()
        if not any(_covers(entry, module) for entry in entries)
    )

    assert uncovered == [], (
        f"a change to these modules would not start the Azurite lane on {event}: add them to "
        f"on.{event}.paths of {TABLE_WORKFLOW.relative_to(ROOT).as_posix()}"
    )


@pytest.mark.parametrize("event", LANE_EVENTS)
def test_the_lane_filter_covers_every_test_module_the_lane_imports(event: str) -> None:
    entries = _lane_paths(event)

    uncovered = sorted(
        module
        for module in _lane_test_closure() | set(LANE_SOURCE_DEPENDENCIES)
        if not any(_covers(entry, module) for entry in entries)
    )

    assert uncovered == [], (
        f"a change to these modules would not start the Azurite lane on {event}: add them to "
        f"on.{event}.paths of {TABLE_WORKFLOW.relative_to(ROOT).as_posix()}"
    )


def test_the_lane_test_modules_are_the_ones_the_lane_runs() -> None:
    command = _step(TABLE_WORKFLOW, "run", "pytest")["run"]
    assert all(module in command for module in LANE_TEST_MODULES)


def test_the_import_scan_follows_imports_and_ignores_other_packages() -> None:
    source = (
        "import os\nfrom tests import helper\nfrom tests.sub import thing as t\n"
        "import tests.other\nfrom .local import x\nfrom langgraph import tests\n"
    )
    assert _tests_imports(source) == {
        "tests",
        "tests.helper",
        "tests.sub",
        "tests.sub.thing",
        "tests.other",
    }


def test_the_lane_filters_of_pull_request_and_push_list_the_same_paths() -> None:
    assert sorted(_lane_paths("push")) == sorted(_lane_paths("pull_request")), (
        "on.pull_request.paths and on.push.paths of the lane must list the same paths"
    )


@pytest.mark.parametrize("event", LANE_EVENTS)
def test_every_entry_of_the_lane_filter_names_something_that_exists(event: str) -> None:
    missing: list[str] = []
    for pattern in _lane_paths(event):
        entry, is_directory = _plain_path(pattern)
        target = ROOT / entry
        if not (target.is_dir() if is_directory else target.is_file()):
            missing.append(pattern)

    assert missing == [], f"on.{event}.paths of the lane lists paths that do not exist"


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        pytest.param("src/pkg/**", "src/pkg/_threads.py", True, id="directory-file"),
        pytest.param("src/pkg/**", "src/pkg/sub/mod.py", True, id="directory-nested"),
        pytest.param("src/pkg/**", "src/pkg_other/mod.py", False, id="directory-name-prefix"),
        pytest.param("src/pkg/**", "src/other/pkg/mod.py", False, id="directory-not-at-root"),
        pytest.param("src/pkg/mod.py", "src/pkg/mod.py", True, id="file-exact"),
        pytest.param("src/pkg/mod.py", "src/pkg/mod.pyc", False, id="file-suffix"),
        pytest.param("src/pkg/mod.py", "src/pkg/sub/mod.py", False, id="file-other-directory"),
    ],
)
def test_the_filter_model_matches_paths_the_way_github_does(
    pattern: str, path: str, expected: bool
) -> None:
    assert _covers(pattern, path) is expected


@pytest.mark.parametrize(
    "pattern",
    ["src/*.py", "src/**/mod.py", "src/pkg/mod?.py", "!src/pkg/**", "src/[a].py", "src/pkg/**/**"],
)
def test_the_filter_model_refuses_globs_it_does_not_model(pattern: str) -> None:
    with pytest.raises(AssertionError, match="does not model"):
        _covers(pattern, "src/pkg/mod.py")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("store.try_acquire_run_lock(thread_id)", True, id="attribute-call"),
        pytest.param("renew = getattr(store, 'renew_run_lock', None)", True, id="string-lookup"),
        pytest.param("class S:\n    def release_run_lock(self): ...", True, id="definition"),
        pytest.param("class S:\n    async def reset_stale_locks(self): ...", True, id="async"),
        pytest.param('"""Calls try_acquire_run_lock."""\nvalue = 1', False, id="docstring-mention"),
        pytest.param(
            "# renew_run_lock is called elsewhere\nvalue = 1", False, id="comment-mention"
        ),
        pytest.param("store.acquire(thread_id)", False, id="other-method"),
        pytest.param("value = 'not_a_release_run_lock_name'", False, id="longer-string"),
    ],
)
def test_the_scan_counts_uses_of_the_run_lock_methods_and_not_mentions(
    source: str, expected: bool
) -> None:
    assert _uses_run_lock(source) is expected
