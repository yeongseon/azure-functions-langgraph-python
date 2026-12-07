from __future__ import annotations

# allow: SIZE_OK - installation, wheel identity and probe aggregation share one certifier lifecycle.
import argparse
from dataclasses import dataclass
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Final, Literal

PRIMARY_EXAMPLES: Final = (
    "azure_openai_agent",
    "production_persistent_agent",
)
ADAPTER_REQUIREMENT: Final = re.compile(
    r"^\s*azure-functions-langgraph(?P<extras>\[[^]]+])?\s*(?:[<>=!~].*)?$",
    re.IGNORECASE,
)
GRAPH_NAMES: Final = {
    "azure_openai_agent": ("azure_openai_agent", "conversation_agent", "tool_calling_agent"),
    "production_persistent_agent": ("production_persistent_agent",),
}
# Modules that each build one Azure OpenAI client when imported in azure_openai mode.
MODEL_MODULES: Final = {
    "azure_openai_agent": ("graph", "conversation_graph", "tool_graph"),
    "production_persistent_agent": ("graph",),
}


@dataclass(frozen=True, slots=True)
class _PrimaryCertificationConfig:
    lane: Literal["published", "candidate"]
    wheel: Path | None
    output_dir: Path
    python: str
    uv: str


def adapter_free_requirements(requirements: Path) -> str:
    lines = requirements.read_text().splitlines(keepends=True)
    return "".join(line for line in lines if ADAPTER_REQUIREMENT.fullmatch(line.strip()) is None)


def _adapter_extras(requirements: Path) -> str:
    for line in requirements.read_text().splitlines():
        match = ADAPTER_REQUIREMENT.fullmatch(line.strip())
        if match is not None:
            return match.group("extras") or ""
    raise RuntimeError(f"missing azure-functions-langgraph requirement: {requirements}")


def parse_args(argv: list[str] | None = None) -> CertificationConfig:
    parser = argparse.ArgumentParser(
        description="Opt-in clean installs of primary and pinned upstream examples (requires PyPI)."
    )
    parser.add_argument("lane", choices=("published", "candidate"))
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--python", default="3.11")
    args = _parse_upstream_arguments(parser, argv)
    lane: Literal["published", "candidate"] = args.lane
    if lane == "published" and args.wheel is not None:
        parser.error("the published lane installs requirements unchanged")
    if lane == "candidate" and args.wheel is None:
        parser.error("the candidate lane requires --wheel")
    output_dir = args.output_dir or Path(tempfile.mkdtemp(prefix=f"primary-examples-{lane}-"))
    return _config_with_upstream(
        args,
        lane=lane,
        wheel=args.wheel.resolve() if args.wheel is not None else None,
        output_dir=output_dir.resolve(),
        python=args.python,
        uv=args.uv,
    )


def _run(command: list[str], *, env: dict[str, str] | None = None, cwd: Path | None = None) -> str:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode != 0:
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(command)}\n{output}")
    return output


def _venv_env(venv: Path) -> dict[str, str]:
    return _isolated_venv_env(venv)


def _install(config: CertificationConfig, requirements: Path, venv: Path) -> None:
    _run([config.uv, "venv", "--python", config.python, str(venv)])
    env = _venv_env(venv)
    constraints = (
        ["langgraph==1.0.0", "langgraph-prebuilt<1.0.9"]
        if config.dependencies == "minimum"
        else ["langgraph>=1.0,<2.0"]
    )
    constraint_file = venv.parent / "dependency-constraints.txt"
    constraint_file.write_text("\n".join(constraints) + "\n")
    install_options = ["--constraint", str(constraint_file)]
    if config.parity and "official_langgraph_streaming" in config.examples:
        install_options.append("azurefunctions-extensions-http-fastapi>=1.0,<2")
    match config.lane:
        case "published":
            _run(
                [
                    config.uv,
                    "pip",
                    "install",
                    "--only-binary",
                    "azure-functions-langgraph",
                    *install_options,
                    "-r",
                    str(requirements),
                ],
                env=env,
            )
        case "candidate":
            if config.wheel is None:
                raise RuntimeError("candidate wheel was not parsed")
            generated = venv.parent / "requirements-without-adapter.txt"
            generated.write_text(adapter_free_requirements(requirements))
            wheel_requirement = (
                f"azure-functions-langgraph{_adapter_extras(requirements)} "
                f"@ {config.wheel.resolve().as_uri()}"
            )
            _run(
                [
                    config.uv,
                    "pip",
                    "install",
                    *install_options,
                    "-r",
                    str(generated),
                    wheel_requirement,
                ],
                env=env,
            )
    _run([config.uv, "pip", "check"], env=env)


def _primary_smoke(example: str, venv: Path, repo: Path, lane: str) -> tuple[str, str]:
    python = venv / "bin" / "python"
    example_dir = repo / "examples" / example
    fake_env = {
        **os.environ,
        "AGENT_MODEL_MODE": "fake",
        "AZURE_STORAGE_CONNECTION_STRING": (
            "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
            "AccountKey=Eby8vdM02xNOcqFeqCnf2w==;BlobEndpoint=http://127.0.0.1:10000/"
            "devstoreaccount1;TableEndpoint=http://127.0.0.1:10002/devstoreaccount1;"
        ),
        "LANGGRAPH_AUTO_CREATE_STORAGE": "false",
    }
    fake_code = (
        "from pathlib import Path\n"
        "import azure_functions_langgraph\n"
        "import function_app\n"
        "graphs = function_app.langgraph_app.get_app_metadata().graphs\n"
        f"for name in {GRAPH_NAMES[example]!r}:\n"
        "    metadata = graphs[name]\n"
        "    assert any(route.method == 'POST' and route.path.endswith('/invoke') "
        "for route in metadata.routes)\n"
        "module_path = Path(azure_functions_langgraph.__file__).resolve()\n"
        f"repo = Path({str(repo)!r}).resolve()\n"
        f"assert {lane!r} != 'candidate' or not module_path.is_relative_to(repo)\n"
        "print(f'adapter={module_path}')\n"
        "print(f'routes={[route.path for route in metadata.routes]}')\n"
    )
    fake_output = _run([str(python), "-c", fake_code], env=fake_env, cwd=example_dir)

    real_env = {
        **os.environ,
        "AGENT_MODEL_MODE": "azure_openai",
        "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/",
        "AZURE_OPENAI_DEPLOYMENT": "certification-deployment",
        "AZURE_OPENAI_API_KEY": "not-a-real-key",
        "AZURE_OPENAI_USE_ENTRA_ID": "false",
    }
    real_code = (
        "from unittest.mock import patch\n"
        "with patch('langchain_openai.AzureChatOpenAI') as client:\n"
        "    client.return_value.bind_tools.return_value = client.return_value\n"
        f"    import {', '.join(MODEL_MODULES[example])}\n"
        f"    assert client.call_count == {len(MODEL_MODULES[example])}\n"
        "    kwargs = client.call_args.kwargs\n"
        "    assert kwargs['azure_deployment'] == 'certification-deployment'\n"
        "    print(f'mocked AzureChatOpenAI kwargs={sorted(kwargs)}')\n"
    )
    real_output = _run([str(python), "-c", real_code], env=real_env, cwd=example_dir)
    return fake_output, real_output


def _certify_negative_fixture(config: CertificationConfig, repo: Path) -> None:
    venv = config.output_dir / "negative-venv"
    _run([config.uv, "venv", "--clear", "--python", config.python, str(venv)])
    result = subprocess.run(
        [
            config.uv,
            "pip",
            "install",
            "-r",
            str(repo / "tests/fixtures/example_certification/incompatible/requirements.txt"),
        ],
        env=_venv_env(venv),
        capture_output=True,
        text=True,
        check=False,
    )
    (config.output_dir / "negative-resolution.txt").write_text(result.stdout + result.stderr)
    if result.returncode == 0:
        raise RuntimeError("deliberately incompatible dependency fixture unexpectedly resolved")


OFFICIAL_EXAMPLES: Final = ("official_langgraph_basic", "official_langgraph_conversation")
PARITY_EXAMPLES: Final = (
    "official_langgraph_basic",
    "official_langgraph_calculator",
    "official_langgraph_functional",
    "official_langgraph_interrupt",
    "official_langgraph_streaming",
    "official_langgraph_parallel",
    "official_langgraph_interrupt_v3",
)
GRAPH_NAMES.update(
    official_langgraph_basic=("official_basic",),
    official_langgraph_conversation=("official_conversation",),
)


@dataclass(frozen=True, slots=True)
class CertificationConfig(_PrimaryCertificationConfig):
    examples: tuple[str, ...] = (*PRIMARY_EXAMPLES, *OFFICIAL_EXAMPLES)
    local_host: bool = False
    host_port: int = 7571
    storage_port: int = 15000
    parity: bool = False
    dependencies: Literal["minimum", "current"] = "current"


def _parse_upstream_arguments(
    parser: argparse.ArgumentParser, argv: list[str] | None
) -> argparse.Namespace:
    parser.add_argument("--uv", default=os.environ.get("UV", "uv"))
    parser.add_argument("--dependencies", choices=("minimum", "current"), default="current")
    parser.add_argument(
        "--ci-roster", action="store_true", help="Require the complete CI parity roster"
    )
    parser.add_argument(
        "--examples",
        nargs="+",
        choices=(*PRIMARY_EXAMPLES, *OFFICIAL_EXAMPLES, *PARITY_EXAMPLES),
    )
    parser.add_argument(
        "--parity", action="store_true", help="Compare wired manifest cases locally; never Azure"
    )
    parser.add_argument(
        "--local-host", action="store_true", help="Run upstream hosts with key auth"
    )
    parser.add_argument("--host-port", type=int, default=7571)
    parser.add_argument(
        "--storage-port", type=int, default=15000, help="First of three Azurite ports"
    )
    args = parser.parse_args(argv)
    if args.ci_roster:
        policy = importlib.import_module(
            f"{__package__}.parity_policy" if __package__ else "parity_policy"
        )
        if not args.parity or set(args.examples or ()) != policy.CI_ROSTER[args.lane]:
            parser.error("--ci-roster requires every CI parity example explicitly")
    if args.parity:
        args.examples = args.examples or PARITY_EXAMPLES[:3]
        if any(example not in PARITY_EXAMPLES for example in args.examples):
            parser.error("--parity requires a wired official case; see report for deferred cases")
    elif args.examples and any(example in PARITY_EXAMPLES[1:] for example in args.examples):
        parser.error(
            "calculator, functional, interrupt, streaming and parallel cases "
            "require the explicit --parity lane"
        )
    return args


def _config_with_upstream(
    args: argparse.Namespace,
    *,
    lane: Literal["published", "candidate"],
    wheel: Path | None,
    output_dir: Path,
    python: str,
    uv: str,
) -> CertificationConfig:
    return CertificationConfig(
        lane=lane,
        wheel=wheel,
        output_dir=output_dir,
        python=python,
        uv=uv,
        examples=tuple(args.examples or (*PRIMARY_EXAMPLES, *OFFICIAL_EXAMPLES)),
        local_host=args.local_host,
        host_port=args.host_port,
        storage_port=args.storage_port,
        parity=args.parity,
        dependencies=args.dependencies,
    )


def _isolated_venv_env(venv: Path) -> dict[str, str]:
    env = {**os.environ, "VIRTUAL_ENV": str(venv), "UV_LINK_MODE": "copy"}
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["LANGCHAIN_TRACING_V2"] = "false"
    env["LANGSMITH_TRACING"] = "false"
    env["PATH"] = str(venv / "bin") + os.pathsep + os.environ.get("PATH", "")
    return env


def _smoke(example: str, venv: Path, repo: Path, lane: str) -> tuple[str, str]:
    if example in OFFICIAL_EXAMPLES:
        return _run(
            [str(venv / "bin/python"), str(repo / "scripts/certify_upstream_examples.py"), example],
            env=_venv_env(venv),
            cwd=repo / "examples" / example,
        ), "Not applicable: upstream graphs have no live model.\n"
    return _primary_smoke(example, venv, repo, lane)


def _certify_examples(config: CertificationConfig) -> None:
    repo = Path(__file__).resolve().parents[1]
    config.output_dir.mkdir(parents=True, exist_ok=True)
    _certify_negative_fixture(config, repo)
    summary: dict[str, dict[str, str]] = {}
    for example in config.examples:
        example_output = config.output_dir / example
        venv = example_output / "venv"
        if example_output.exists():
            shutil.rmtree(example_output)
        example_output.mkdir(parents=True)
        requirements_example = (
            "official_langgraph_basic" if example in PARITY_EXAMPLES[1:] else example
        )
        requirements = repo / "examples" / requirements_example / "requirements.txt"
        _install(config, requirements, venv)
        env = _venv_env(venv)
        env["AFLG_PARITY_LANE"] = config.lane
        versions = _run([config.uv, "pip", "freeze"], env=env)
        (example_output / "installed-versions.txt").write_text(versions)
        identity = _run(
            [str(venv / "bin/python"), str(repo / "scripts/certification_inventory.py")],
            env=env,
            cwd=example_output,
        )
        wheel_identity = json.loads(identity)
        wheel_identity["lane"] = config.lane
        wheel_identity["dependencies"] = config.dependencies
        archive = config.wheel
        if config.lane == "published":
            archives = example_output / "wheels"
            _run(
                [
                    config.uv,
                    "tool",
                    "run",
                    "--python",
                    config.python,
                    "--from",
                    "pip",
                    "pip",
                    "download",
                    "--no-deps",
                    "--only-binary=:all:",
                    "--dest",
                    str(archives),
                    f"azure-functions-langgraph=={wheel_identity['version']}",
                ],
                env=env,
            )
            wheels = list(archives.glob("*.whl"))
            if len(wheels) != 1:
                raise RuntimeError("published archive identity requires exactly one wheel")
            archive = wheels[0]
            _run([config.uv, "pip", "install", "--no-deps", "--reinstall", str(archive)], env=env)
            wheel_identity.update(
                json.loads(
                    _run(
                        [
                            str(venv / "bin/python"),
                            str(repo / "scripts/certification_inventory.py"),
                        ],
                        env=env,
                        cwd=example_output,
                    )
                )
            )
        if archive is None:
            raise RuntimeError("certification requires wheel archive identity")
        wheel_identity["filename"] = archive.name
        wheel_identity["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        (example_output / "wheel-identity.json").write_text(
            json.dumps(wheel_identity, indent=2) + "\n"
        )
        if config.parity:
            _run(
                [
                    str(venv / "bin/python"),
                    str(repo / "scripts/certify_upstream_examples.py"),
                    example,
                    "--parity",
                    "--evidence",
                    str(example_output / "parity.json"),
                ],
                env=env,
                cwd=example_output,
            )
            fake_output = (example_output / "parity.json").read_text()
            real_output = json.loads(fake_output)["model"] + "\n"
        else:
            fake_output, real_output = _smoke(example, venv, repo, config.lane)
        (example_output / "fake-route-smoke.txt").write_text(fake_output)
        (example_output / "real-model-construction.txt").write_text(real_output)
        if config.local_host and (example in OFFICIAL_EXAMPLES or config.parity):
            if example == "official_langgraph_streaming":
                _run(
                    [
                        str(venv / "bin/python"),
                        str(repo / "scripts/certify_upstream_host.py"),
                        example,
                        "--host-port",
                        str(config.host_port),
                        "--storage-port",
                        str(config.storage_port),
                        "--evidence",
                        str(example_output / "local-host-true.json"),
                        "--parity",
                        "--true-streaming",
                    ],
                    env=env,
                    cwd=example_output,
                )
            _run(
                [
                    str(venv / "bin/python"),
                    str(repo / "scripts/certify_upstream_host.py"),
                    example,
                    "--host-port",
                    str(config.host_port),
                    "--storage-port",
                    str(config.storage_port),
                    "--evidence",
                    str(example_output / "local-host.json"),
                    *(["--parity"] if config.parity else []),
                ],
                env=env,
                cwd=example_output,
            )
        summary[example] = {
            "requirements": str(requirements.relative_to(repo)),
            "versions": f"{example}/installed-versions.txt",
            "fake_smoke": f"{example}/fake-route-smoke.txt",
            "real_model": f"{example}/real-model-construction.txt",
        }
        if config.local_host and (example in OFFICIAL_EXAMPLES or config.parity):
            summary[example]["local_host"] = f"{example}/local-host.json"
        action = "collected parity observations" if config.parity else "certified"
        print(f"{action} {config.lane}: {example}")
    (config.output_dir / "summary.json").write_text(
        json.dumps({"lane": config.lane, "python": config.python, "examples": summary}, indent=2)
        + "\n"
    )
    print(f"certification artifacts: {config.output_dir}")


def certify(config: CertificationConfig) -> None:
    if not config.parity:
        _certify_examples(config)
        return
    manifest_report = importlib.import_module(
        f"{__package__}.parity_report" if __package__ else "parity_report"
    ).manifest_report

    config.output_dir.mkdir(parents=True, exist_ok=True)
    for example in config.examples:
        for filename in ("parity.json", "local-host.json", "local-host-true.json"):
            (config.output_dir / example / filename).unlink(missing_ok=True)
    try:
        _certify_examples(config)
    finally:
        complete = manifest_report(
            config.output_dir,
            config.examples,
            config.local_host,
            dependencies=config.dependencies,
            artifact_lane=config.lane,
        )
    if not complete:
        raise RuntimeError("parity evidence incomplete; see parity-summary.json")


if __name__ == "__main__":
    certify(parse_args())
