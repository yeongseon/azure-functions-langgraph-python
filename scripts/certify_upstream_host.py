"""Opt-in LOCAL host proof; temporary secrets/logs are destroyed, never evidence."""

# allow: SIZE_OK - one nested process/temporary-secret scope owns the host cleanup boundary.

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.client import HTTPConnection
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
from typing import Any

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "example",
        choices=(
            "official_deep_agents",
            "official_langchain_agent",
            "official_langgraph_basic",
            "official_langgraph_conversation",
            "official_langgraph_calculator",
            "official_langgraph_functional",
            "official_langgraph_interrupt",
            "official_langgraph_interrupt_v3",
            "official_langgraph_streaming",
            "official_langgraph_parallel",
        ),
    )
    parser.add_argument("--host-port", type=int, default=7571)
    parser.add_argument("--storage-port", type=int, default=15000)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--parity", action="store_true")
    parser.add_argument("--true-streaming", action="store_true")
    cli_args = parser.parse_args()
    if (
        not cli_args.evidence
        or cli_args.evidence.startswith("-")
        or cli_args.evidence.endswith(("/", "/.", "/.."))
    ):
        parser.error("--evidence must name a file, not a flag or directory")
    cli_args.evidence = Path(cli_args.evidence)
    try:
        if not cli_args.evidence.parent.is_dir():
            parser.error("--evidence parent directory must exist")
        try:
            mode = cli_args.evidence.lstat().st_mode
        except FileNotFoundError:
            mode = stat.S_IFREG
        if not stat.S_ISREG(mode):
            parser.error("--evidence must name a regular file")
        cli_args.evidence = cli_args.evidence.resolve()
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(f"invalid --evidence path: {error}")
    if not 1 <= cli_args.host_port <= 65535 or not 1 <= cli_args.storage_port <= 65533:
        parser.error("host port must be 1..65535 and storage base port must be 1..65533")
    azurite_ports = set(range(cli_args.storage_port, cli_args.storage_port + 3))
    if cli_args.host_port in azurite_ports:
        parser.error(
            f"host port {cli_args.host_port} conflicts with Azurite ports {sorted(azurite_ports)}"
        )
    if cli_args.example in {"official_langchain_agent", "official_deep_agents"} and (
        cli_args.true_streaming or not cli_args.parity
    ):
        parser.error("adoption requires --parity and buffered streaming only")
    if cli_args.example in {"official_langchain_agent", "official_deep_agents"}:
        try:
            cli_args.evidence.unlink(missing_ok=True)
        except (OSError, ValueError) as error:
            parser.error(f"cannot invalidate --evidence: {error}")
from certify_primary_examples import _run
from certify_upstream_examples import message_contents

ROOT = Path(__file__).resolve().parents[1]
STORAGE_KEY = (
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="
)


def parity_request(
    port: int, path: str, operation: str, payload: dict[str, Any], key: str
) -> tuple[int, str]:
    route = (
        "/api/parity-trace"
        if operation == "trace"
        else path + "/threads/" + str(payload["thread_id"]) + "/state"
        if operation == "state"
        else path + "_modes/stream"
        if operation == "stream-modes"
        else path + "/" + operation
    )
    return request_text(port, route, None if operation in {"state", "trace"} else payload, key)


def reject_deep_invoke_without_key(port: int, path: str, payload: dict[str, Any]) -> None:
    if not path.endswith("/official_deep_agents"):
        return
    for rejected_key in ("", "wrong-offline-key"):
        if request(port, path + "/invoke", payload, rejected_key)[0] != 401:
            raise RuntimeError("unauthorized Deep Agents invoke accepted")


def verify_deep_worker_record(port: int, key: str, result: dict[str, Any]) -> None:
    if result.get("case_id") != "deep-agents-quickstart":
        return
    status, record = request_text(port, "/api/parity-wheel-record", key=key)
    if status != 200 or record != result["installed_wheel_record_sha256"]:
        raise RuntimeError("Deep Agents worker and controller wheel RECORD differ")
    result["environment"]["worker_wheel_record_sha256"] = record


@contextmanager
def child(
    command: list[str], directory: Path, env: dict[str, str]
) -> Iterator[subprocess.Popen[bytes]]:
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            command,
            cwd=directory,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            yield process
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            except ProcessLookupError:
                process.wait()
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def request(
    port: int, path: str, payload: dict[str, Any] | None = None, key: str = ""
) -> tuple[int, dict[str, Any]]:
    status, body = request_text(port, path, payload, key)
    return status, json.loads(body) if body else {}


def request_text(
    port: int, path: str, payload: dict[str, Any] | None = None, key: str = ""
) -> tuple[int, str]:
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["x-functions-key"] = key
        connection.request(
            "POST" if payload is not None else "GET",
            path,
            json.dumps(payload) if payload is not None else None,
            headers,
        )
        response = connection.getresponse()
        if (
            path.startswith(
                ("/api/graphs/official_langchain_agent/", "/api/graphs/official_deep_agents/")
            )
            and response.status == 200
        ):
            expected = "text/event-stream" if path.endswith("/stream") else "application/json"
            if response.getheader("Content-Type", "").split(";")[0] != expected:
                raise RuntimeError("LangChain host response Content-Type mismatch")
        body = response.read()
        return response.status, body.decode()
    finally:
        connection.close()


def verify_calls(port: int, name: str, key: str) -> dict[str, Any]:
    path = f"/api/graphs/{name}/invoke"
    payload: dict[str, Any] = {
        "input": {"messages": [{"role": "human", "content": "Hi"}]},
        "config": {"configurable": {"thread_id": "a"}},
    }
    status, _ = request(port, path, payload)
    if status != 401:
        raise RuntimeError("keyless invoke must be rejected")
    wrong_key = ("A" if key.startswith("B") else "B") + key[1:]
    status, _ = request(port, path, payload, wrong_key)
    if status != 401:
        raise RuntimeError("wrong-key invoke must be rejected")
    status, output = request(port, path, payload, key)
    if status != 200:
        raise RuntimeError("authorized first invoke failed")
    first = message_contents(output["output"])
    if name == "official_basic":
        if first != ["Hi", "Hello!"] or output["output"]["extra_field"] != 10:
            raise RuntimeError("basic host output differs from upstream baseline")
        return {
            "keyless_status": 401,
            "wrong_key_status": 401,
            "authorized_status": 200,
            "contents": [first],
        }
    payload["input"]["messages"][0]["content"] = "Continue"
    status, output = request(port, path, payload, key)
    if status != 200:
        raise RuntimeError("authorized continuation invoke failed")
    second = message_contents(output["output"])
    payload["config"]["configurable"]["thread_id"] = "b"
    payload["input"]["messages"][0]["content"] = "Separate"
    status, output = request(port, path, payload, key)
    if status != 200:
        raise RuntimeError("authorized isolated invoke failed")
    isolated = message_contents(output["output"])
    if first != ["Hi", "observed 1 human turn(s)"]:
        raise RuntimeError("first invoke differs from upstream baseline")
    if second != ["Hi", "observed 1 human turn(s)", "Continue", "observed 2 human turn(s)"]:
        raise RuntimeError("continuation lost conversation state")
    if isolated != ["Separate", "observed 1 human turn(s)"]:
        raise RuntimeError("isolated thread contains unexpected conversation state")
    return {
        "keyless_status": 401,
        "wrong_key_status": 401,
        "authorized_status": 200,
        "contents": [first, second, isolated],
        "continuity": True,
        "isolation": True,
    }


def executable(name: str) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        raise RuntimeError(f"local certification requires {name} on PATH")
    return str(Path(resolved).resolve())


def interrupted(signum: int, _frame: object) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def install_termination_handlers() -> None:
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, interrupted)


def stage_adoption_or_functional(example: str, app: Path, env: dict[str, str]) -> None:
    if example == "official_deep_agents":
        from parity_cases.deep_agents import stage_host as stage_deep

        stage_deep(app, env)
    elif example == "official_langchain_agent":
        from parity_cases.langchain_agent import stage_host

        stage_host(app, env)
    elif example == "official_langgraph_parallel":
        from parity_cases.parallel_send import stage as stage_parallel

        stage_parallel(app)
    else:
        from parity_cases.functional_task import stage

        stage(app)


def require_adoption_success(example: str, result: dict[str, Any]) -> None:
    if (
        example in {"official_langchain_agent", "official_deep_agents"}
        and result.get("outcome") != "pass"
    ):
        raise RuntimeError("LangChain local-host comparison failed")


def validate_adoption_options(args: argparse.Namespace) -> None:
    if args.example in {"official_langchain_agent", "official_deep_agents"} and (
        args.true_streaming or not args.parity
    ):
        raise ValueError("adoption requires --parity and buffered streaming only")


def invalidate_adoption_evidence(
    args: argparse.Namespace, *, evidence_invalidated: bool = False
) -> None:
    validate_adoption_options(args)
    if (
        args.example in {"official_langchain_agent", "official_deep_agents"}
        and not evidence_invalidated
    ):
        args.evidence.unlink(missing_ok=True)


def write_host_evidence(args: argparse.Namespace, result: dict[str, Any]) -> None:
    if args.example == "official_deep_agents" and (
        not result.get("environment", {}).get("worker_wheel_record_sha256")
        or result["environment"]["worker_wheel_record_sha256"]
        != result.get("installed_wheel_record_sha256")
    ):
        raise RuntimeError("Deep Agents host report lacks verified worker wheel identity")
    if args.example in {"official_langchain_agent", "official_deep_agents"}:
        result["level"] = "local-host"
    try:
        if args.evidence.is_symlink():
            raise OSError("evidence file is a symlink; refusing to overwrite")
        args.evidence.write_text(json.dumps(result, indent=2) + "\n")
    except (OSError, ValueError) as error:
        raise RuntimeError(f"cannot write evidence: {error}") from error
    require_adoption_success(args.example, result)


def run(args: argparse.Namespace, *, evidence_invalidated: bool = False) -> None:
    invalidate_adoption_evidence(args, evidence_invalidated=evidence_invalidated)
    func = executable("func")
    azurite_executable = executable("azurite")
    for port in (args.host_port, *range(args.storage_port, args.storage_port + 3)):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", port))
    env = {**os.environ}
    env.pop("PYTHONPATH", None)
    with tempfile.TemporaryDirectory(prefix="upstream-host-") as temporary:
        root = Path(temporary)
        app = root / "app"
        app.mkdir()
        if args.example in {
            "official_langchain_agent",
            "official_deep_agents",
            "official_langgraph_functional",
            "official_langgraph_parallel",
        }:
            stage_adoption_or_functional(args.example, app, env)
        elif args.example.startswith("official_langgraph_interrupt"):
            from parity_cases.interrupt_resume import stage as stage_interrupt

            stage_interrupt(app)
        elif args.example == "official_langgraph_streaming":
            from parity_cases.streaming_updates import stage

            stage(app, args.true_streaming)
            if args.true_streaming:
                env["PYTHON_ENABLE_INIT_INDEXING"] = "1"
        elif args.example == "official_langgraph_calculator":
            from certify_parity import stage_calculator

            stage_calculator(app)
        else:
            for source in (ROOT / "examples" / args.example).iterdir():
                if source.suffix == ".py" or source.name == "host.json":
                    shutil.copyfile(source, app / source.name)
        if args.parity:
            from certify_parity import stage_environment_probe

            stage_environment_probe(app)
            if args.example.endswith("streaming") and args.true_streaming:
                from parity_cases.streaming_delivery import stage_environment

                stage_environment(app)
        secret_dir = root / "secrets/functions/secrets"
        secret_dir.mkdir(mode=0o700, parents=True)
        key = secrets.token_urlsafe(32)
        (secret_dir / "host.json").write_text(
            json.dumps(
                {
                    "masterKey": {
                        "name": "master",
                        "value": secrets.token_urlsafe(32),
                        "encrypted": False,
                    },
                    "functionKeys": [{"name": "default", "value": key, "encrypted": False}],
                    "systemKeys": [],
                }
            )
        )
        connection = (
            f"DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey={STORAGE_KEY};"
            + ";".join(
                f"{service.title()}Endpoint=http://127.0.0.1:"
                f"{args.storage_port + offset}/devstoreaccount1"
                for offset, service in enumerate(("blob", "queue", "table"))
            )
        )
        env.update(
            {
                "TMPDIR": str(root),
                "FUNCTIONS_WORKER_RUNTIME": "python",
                "AzureWebJobsStorage": connection,
                "AZURE_STORAGE_CONNECTION_STRING": connection,
                "AzureWebJobsSecretStorageType": "files",
                "PYTHON_ISOLATE_WORKER_DEPENDENCIES": "1",
            }
        )
        azurite = [
            azurite_executable,
            "--silent",
            "--skipApiVersionCheck",
            "--location",
            str(root / "data"),
        ]
        for offset, service in enumerate(("blob", "queue", "table")):
            azurite.extend(
                [
                    f"--{service}Host",
                    "127.0.0.1",
                    f"--{service}Port",
                    str(args.storage_port + offset),
                ]
            )
        with child(azurite, root, env):
            with child(
                [func, "start", "--python", "--port", str(args.host_port), "--enableAuth"],
                app,
                env,
            ) as host:
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline and host.poll() is None:
                    try:
                        if request(args.host_port, "/api/health")[0] == 200:
                            break
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.5)
                else:
                    raise RuntimeError("local Functions host readiness failed; raw logs discarded")
                name = (
                    "official_basic"
                    if args.example == "official_langgraph_basic"
                    else "official_conversation"
                )
                if args.parity:
                    from certify_parity import payloads
                    from certify_parity import run as run_parity

                    name = (
                        "official_basic"
                        if args.example.endswith("basic")
                        else "official_functional"
                        if args.example.endswith("functional")
                        else "official_streaming"
                        if args.example.endswith("streaming")
                        else "official_calculator"
                    )
                    name = {
                        "official_langchain_agent": "official_langchain_agent",
                        "official_deep_agents": "official_deep_agents",
                        "official_langgraph_parallel": "official_parallel",
                        "official_langgraph_interrupt": "official_interrupt",
                        "official_langgraph_interrupt_v3": "official_interrupt",
                    }.get(args.example, name)
                    probe_payload = payloads(args.example)[0]
                    path = f"/api/graphs/{name}"
                    reject_deep_invoke_without_key(args.host_port, path, probe_payload)
                    for rejected_key in ("", "wrong-" + key):
                        if (
                            request(
                                args.host_port,
                                path + "/stream",
                                probe_payload,
                                rejected_key,
                            )[0]
                            != 401
                        ):
                            raise RuntimeError("unauthorized parity stream accepted")
                    result = run_parity(
                        args.example,
                        lambda operation, payload: parity_request(
                            args.host_port, path, operation, payload, key
                        ),
                    ).model_dump(mode="json")
                    if args.example.endswith("streaming"):
                        from parity_cases.streaming_delivery import probe

                        delivery = probe(args.host_port, key, args.true_streaming)
                        if result["outcome"] == "blocked":
                            result["diagnostics"]["legacy_v1_delivery"] = delivery
                        else:
                            result["comparisons"].update(delivery)
                        if not all(delivery.values()):
                            result["outcome"] = "fail"
                        result["environment"]["transport"] = (
                            "true HTTP streaming" if args.true_streaming else "buffered SSE"
                        )
                    status, worker = request(args.host_port, "/api/parity-environment", key=key)
                    if status != 200 or worker.pop("adapter_installed", False) is not True:
                        raise RuntimeError("host did not prove an installed adapter")
                    if any(
                        worker.get(name) != value
                        for name, value in result["environment"].items()
                        if name not in {"platform", "transport", "artifact_lane"}
                    ):
                        raise RuntimeError("native and host dependency environments differ")
                    result["environment"]["worker_versions"] = json.dumps(worker, sort_keys=True)
                    verify_deep_worker_record(args.host_port, key, result)
                else:
                    result = verify_calls(args.host_port, name, key)
        result.update(
            {
                "scope": "local host only; no Azure plan exercised",
                "python": platform.python_version(),
                "date": datetime.now(UTC).date().isoformat(),
                "versions": {
                    d: version(d)
                    for d in ("azure-functions-langgraph", "langgraph", "langchain-core")
                },
                "core_tools": _run([func, "--version"]).strip(),
                "azurite": _run([azurite_executable, "--version"]).strip(),
            }
        )
        if args.parity:
            for field in ("scope", "python", "date", "versions", "core_tools", "azurite"):
                value = result.pop(field)
                result["environment"][field] = (
                    value if isinstance(value, str) else json.dumps(value)
                )
            result["environment"]["cleanup"] = (
                "owned process groups stopped; temporary keys/logs/storage removed on context exit"
            )
    write_host_evidence(args, result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    install_termination_handlers()
    run(cli_args, evidence_invalidated=True)
