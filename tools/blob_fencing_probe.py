"""Reproducible Blob fencing feasibility probe for issue #1098.

Checks, with the synchronous and the native asynchronous Azure Storage SDK clients,
the primitives the proposed single authority blob would rely on: a conditional
replacement carrying the original acquisition's lease ID plus the expected ETag.
It does not implement or test the adapter's checkpoint saver.

Evidence levels are never mixed:

* ``--target azurite``: local emulator observations. ``service_semantics_proven`` is
  always ``false``. Known emulator differences are recorded as such, not hidden.
* ``--target azure``: real service evidence. Refused unless the run is explicitly
  acknowledged (see "Real Azure run"). This script never creates Azure resources;
  it uses a pre-created storage account and only deletes containers it created itself.

Pinned validation environment (record these in any report):

* Python 3.11, ``tools/blob_fencing_probe-requirements.txt`` (azure-storage-blob 12.28.0,
  aiohttp for the async client)
* REST API version ``2025-07-05`` (passed explicitly as ``api_version``)
* Azurite 3.35.0 (command below), started with ``--skipApiVersionCheck`` so the pinned REST API
  version is accepted

Offline run::

    uv venv --python 3.11 /tmp/probe-venv
    uv pip install --python /tmp/probe-venv/bin/python \
        -r tools/blob_fencing_probe-requirements.txt
    npx azurite@3.35.0 --silent --skipApiVersionCheck --location "$(mktemp -d)" --blobPort 10000 &
    /tmp/probe-venv/bin/python tools/blob_fencing_probe.py --target azurite \
        --report probe-report.json

Real Azure run (needs explicit maintainer authorization; none is implied by this file):

* Prerequisites: a disposable resource group tagged ``owner``, ``purpose=issue-1098`` and
  ``expires``, one Standard_LRS Hot StorageV2 account, no Function App, synthetic data only.
  Create and delete them yourself with ``az``; this probe never provisions anything.
* Preferred, Microsoft Entra ID: sign in (for example ``az login``), give your identity the
  ``Storage Blob Data Contributor`` role on the account, and export
  ``AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net``. This works on
  subscriptions that disable shared-key access. The credential is ``DefaultAzureCredential``
  (``azure-identity`` is in the requirements file).
* Alternative, account key: export ``AZURE_STORAGE_CONNECTION_STRING``. If both are set the account
  URL (Entra ID) is used.
* In both cases export ``FENCING_PROBE_ACK=I-HAVE-APPROVAL`` and pass
  ``--confirm-account <storage account name>``. The probe aborts after ``--max-seconds`` (at most
  10800) or ``--max-operations`` storage calls and deletes only the containers it created.
* Teardown, ownership-checked: ``az group show -n <rg> --query tags`` must show your ``owner`` tag
  and the expected name prefix before ``az group delete -n <rg> --yes --no-wait``; then
  ``az group exists -n <rg>`` must print ``false``.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
import platform
import re
import sys
import time
from typing import Any
from urllib.parse import urlparse
import uuid

from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from azure.storage.blob import BlobBlock, BlobLeaseClient, BlobServiceClient
from azure.storage.blob.aio import BlobLeaseClient as AsyncBlobLeaseClient
from azure.storage.blob.aio import BlobServiceClient as AsyncBlobServiceClient

API_VERSION = "2025-07-05"
AZURITE_VERSION = "3.35.0"
AZURITE_CONNECTION = (
    "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
    "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;"
    "BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
)  # the public, documented Azurite development credential
MAX_SECONDS_CEILING = 10800
LEASE_SECONDS = 15
# Observed Azurite behavior that differs from documented Azure behavior. Only these ids may
# turn a mismatch into EMULATOR-DIFFERENCE on the azurite target; everything else is a FAIL,
# and on the azure target nothing is excused.
KNOWN_EMULATOR_DIFFERENCES = frozenset({"lease-on-missing-blob"})


@dataclass(frozen=True)
class Auth:
    """How the probe reaches the storage account: an account URL with Microsoft Entra ID
    (preferred), or a connection string (account key, and the Azurite emulator)."""

    connection: str = ""
    account_url: str = ""


@dataclass
class Check:
    id: str
    client: str
    expected: str
    observed: str
    status: str
    note: str = ""


@dataclass
class Report:
    target: str
    service_semantics_proven: bool
    versions: dict[str, str]
    account: str
    checks: list[Check] = field(default_factory=list)


class Budget:
    """Hard limits on wall time and storage operations."""

    def __init__(self, max_seconds: int, max_operations: int) -> None:
        self.deadline = time.monotonic() + max_seconds
        self.remaining = max_operations

    def spend(self) -> None:
        self.remaining -= 1
        if self.remaining < 0 or time.monotonic() > self.deadline:
            raise SystemExit("probe aborted: operation or time budget exceeded")


def outcome(exc: BaseException | None) -> str:
    """Normalize a result to ``ok`` or ``<status>/<error code>``."""
    if exc is None:
        return "ok"
    if isinstance(exc, HttpResponseError):
        code = getattr(exc.error_code, "value", exc.error_code)
        return f"{exc.status_code}/{code}"
    return f"{type(exc).__name__}"


class Ops:
    """Uniform awaitable storage operations over the sync or the native async SDK."""

    def __init__(self, mode: str, auth: Auth, container: str, budget: Budget) -> None:
        self.mode = mode
        self.container = container
        self.budget = budget
        self._credential: Any = None
        if auth.account_url:
            if mode == "sync":
                from azure.identity import DefaultAzureCredential

                self._credential = DefaultAzureCredential()
                self._service: Any = BlobServiceClient(
                    auth.account_url, credential=self._credential, api_version=API_VERSION
                )
            else:
                from azure.identity.aio import DefaultAzureCredential as AsyncDefaultCredential

                self._credential = AsyncDefaultCredential()
                self._service = AsyncBlobServiceClient(
                    auth.account_url, credential=self._credential, api_version=API_VERSION
                )
        elif mode == "sync":
            self._service = BlobServiceClient.from_connection_string(
                auth.connection, api_version=API_VERSION
            )
        else:
            self._service = AsyncBlobServiceClient.from_connection_string(
                auth.connection, api_version=API_VERSION
            )

    async def _call(self, result: Any) -> Any:
        self.budget.spend()
        return await result if self.mode == "async" else result

    def _blob(self, name: str) -> Any:
        return self._service.get_blob_client(self.container, name)

    async def create_container(self, metadata: dict[str, str]) -> None:
        await self._call(self._service.create_container(self.container, metadata=metadata))

    async def delete_container(self) -> None:
        await self._call(self._service.delete_container(self.container))

    async def close(self) -> None:
        if self.mode == "async":
            try:
                await self._service.close()
            finally:
                if self._credential is not None:
                    await self._credential.close()
        else:
            try:
                self._service.close()
            finally:
                if self._credential is not None:
                    self._credential.close()

    async def put(
        self,
        name: str,
        data: bytes,
        *,
        lease: str | None = None,
        etag: str | None = None,
        overwrite: bool = True,
    ) -> str:
        kwargs: dict[str, Any] = {"overwrite": overwrite}
        if lease is not None:
            kwargs["lease"] = lease
        if etag is not None:
            kwargs["etag"] = etag
            kwargs["match_condition"] = MatchConditions.IfNotModified
        result = await self._call(self._blob(name).upload_blob(data, **kwargs))
        return str(result["etag"])

    async def read(self, name: str) -> tuple[bytes, str]:
        blob: Any = self._blob(name)
        downloader = await self._call(blob.download_blob())
        data = await downloader.readall() if self.mode == "async" else downloader.readall()
        return bytes(data), str(downloader.properties.etag)

    async def acquire(self, name: str, seconds: int = LEASE_SECONDS) -> Any:
        blob = self._blob(name)
        lease: Any = AsyncBlobLeaseClient(blob) if self.mode == "async" else BlobLeaseClient(blob)
        await self._call(lease.acquire(lease_duration=seconds))
        return lease

    async def renew(self, lease: Any) -> None:
        await self._call(lease.renew())

    async def break_lease(self, lease: Any) -> None:
        await self._call(lease.break_lease(lease_break_period=0))

    async def stage_block(
        self, name: str, block_id: str, data: bytes, *, lease: str | None = None
    ) -> None:
        kwargs: dict[str, Any] = {} if lease is None else {"lease": lease}
        await self._call(self._blob(name).stage_block(block_id, data, **kwargs))

    async def commit_blocks(
        self, name: str, ids: list[str], *, lease: str | None, etag: str | None
    ) -> str:
        kwargs: dict[str, Any] = {}
        if lease is not None:
            kwargs["lease"] = lease
        if etag is not None:
            kwargs["etag"] = etag
            kwargs["match_condition"] = MatchConditions.IfNotModified
        result = await self._call(
            self._blob(name).commit_block_list([BlobBlock(block_id=i) for i in ids], **kwargs)
        )
        return str(result["etag"])

    async def list_names(self, prefix: str) -> list[str]:
        container: Any = self._service.get_container_client(self.container)
        self.budget.spend()
        names: list[str] = []
        if self.mode == "async":
            async for item in container.list_blobs(name_starts_with=prefix):
                names.append(str(item.name))
        else:
            names = [str(item.name) for item in container.list_blobs(name_starts_with=prefix)]
        return names


async def attempt(call: Awaitable[Any]) -> tuple[Any, BaseException | None]:
    try:
        return await call, None
    except (HttpResponseError, ResourceNotFoundError) as exc:
        return None, exc


class Recorder:
    def __init__(self, report: Report, client: str, target: str) -> None:
        self.report = report
        self.client = client
        self.target = target

    def expect(
        self, check_id: str, expected: str, observed: str, note: str = "", *, prefix: bool = False
    ) -> None:
        matched = observed.startswith(expected) if prefix else observed == expected
        if matched:
            status = "PASS"
        elif self.target == "azurite" and check_id in KNOWN_EMULATOR_DIFFERENCES:
            status = "EMULATOR-DIFFERENCE"
        else:
            status = "FAIL"
        self.report.checks.append(Check(check_id, self.client, expected, observed, status, note))


Scenario = Callable[[Ops, Recorder, str], Awaitable[None]]


def authority(commit_id: str, manifest: list[str]) -> bytes:
    return json.dumps({"commit_id": commit_id, "manifest": manifest}).encode()


async def active_lease_and_current_etag(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/active"
    etag = await ops.put(name, authority("c0", []), overwrite=True)
    lease = await ops.acquire(name)
    _, exc = await attempt(ops.put(name, authority("c1", ["a"]), lease=lease.id, etag=etag))
    rec.expect("lease-plus-current-etag", "ok", outcome(exc))
    data, _ = await ops.read(name)
    rec.expect("published-content-visible", "c1", json.loads(data)["commit_id"])


async def stale_etag(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/stale"
    first = await ops.put(name, authority("c0", []))
    lease = await ops.acquire(name)
    await ops.put(name, authority("c1", []), lease=lease.id, etag=first)
    _, exc = await attempt(ops.put(name, authority("c2", []), lease=lease.id, etag=first))
    rec.expect("stale-etag-with-valid-lease", "412/ConditionNotMet", outcome(exc))


async def missing_or_wrong_lease(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/wronglease"
    etag = await ops.put(name, authority("c0", []))
    lease = await ops.acquire(name)
    _, missing = await attempt(ops.put(name, authority("x", []), etag=etag))
    rec.expect("missing-lease-id", "412/LeaseIdMissing", outcome(missing))
    _, wrong = await attempt(ops.put(name, authority("x", []), lease=str(uuid.uuid4()), etag=etag))
    rec.expect("wrong-lease-id", "412/LeaseIdMismatchWithBlobOperation", outcome(wrong))
    _, right = await attempt(ops.put(name, authority("c1", []), lease=lease.id, etag=etag))
    rec.expect("right-lease-id-still-works", "ok", outcome(right))


async def lease_on_missing_blob(ops: Ops, rec: Recorder, run: str) -> None:
    _, exc = await attempt(
        ops.put(f"{run}/never-created", authority("x", []), lease=str(uuid.uuid4()))
    )
    rec.expect(
        "lease-on-missing-blob",
        "412",
        outcome(exc).split("/")[0],
        "Azure rejects a lease ID on a blob that does not exist",
    )


async def expired_lease_and_renewal(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/expired"
    etag = await ops.put(name, authority("c0", []))
    lease = await ops.acquire(name, LEASE_SECONDS)
    await asyncio.sleep(LEASE_SECONDS + 2)
    _, write = await attempt(ops.put(name, authority("c1", []), lease=lease.id, etag=etag))
    rec.expect("write-with-expired-lease", "412/", outcome(write), prefix=True)
    _, renew = await attempt(ops.renew(lease))
    rec.expect("renew-expired-lease-when-unclaimed", "ok", outcome(renew))
    _, after = await attempt(ops.put(name, authority("c2", []), lease=lease.id, etag=etag))
    rec.expect("write-after-renewal", "ok", outcome(after))


async def break_and_successor(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/successor"
    etag = await ops.put(name, authority("c0", []))
    old = await ops.acquire(name)
    await ops.break_lease(old)
    new = await ops.acquire(name)
    rec.expect(
        "successor-acquires-after-break", "different", "different" if new.id != old.id else "same"
    )
    _, stale_writer = await attempt(ops.put(name, authority("late", []), lease=old.id, etag=etag))
    rec.expect(
        "old-owner-rejected-after-successor",
        "412/LeaseIdMismatchWithBlobOperation",
        outcome(stale_writer),
    )
    _, successor = await attempt(ops.put(name, authority("c1", []), lease=new.id, etag=etag))
    rec.expect("successor-publishes", "ok", outcome(successor))


async def delayed_stale_writer(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/delayed"
    etag0 = await ops.put(name, authority("c0", []))
    old = await ops.acquire(name)  # writer A holds the lease and the observed ETag
    await ops.break_lease(old)
    new = await ops.acquire(name)  # successor B takes over and publishes
    etag1 = await ops.put(name, authority("b1", ["b"]), lease=new.id, etag=etag0)
    _, late = await attempt(ops.put(name, authority("a1", ["a"]), lease=old.id, etag=etag0))
    # Both the lease and the ETag are stale; the service may report either condition first.
    rec.expect("delayed-stale-publication-rejected", "412/", outcome(late), prefix=True)
    data, etag_now = await ops.read(name)
    rec.expect("successor-content-untouched", "b1", json.loads(data)["commit_id"])
    rec.expect("successor-etag-untouched", etag1, etag_now)


async def lost_response_and_retry(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/receipt"
    etag0 = await ops.put(name, authority("c0", []))
    lease = await ops.acquire(name)
    commit_id = f"commit-{uuid.uuid4().hex[:8]}"
    await ops.put(name, authority(commit_id, ["m1"]), lease=lease.id, etag=etag0)  # response "lost"
    data, etag_after = await ops.read(name)
    rec.expect("receipt-found-after-lost-response", commit_id, json.loads(data)["commit_id"])
    _, retry = await attempt(
        ops.put(name, authority(commit_id, ["m1"]), lease=lease.id, etag=etag0)
    )
    rec.expect("identical-retry-is-rejected-not-doubled", "412/ConditionNotMet", outcome(retry))
    data2, etag_retry = await ops.read(name)
    rec.expect("identical-retry-leaves-state-unchanged", etag_after, etag_retry)
    rec.expect(
        "identical-retry-reconciles-to-same-commit", commit_id, json.loads(data2)["commit_id"]
    )


async def staged_visibility(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/manifest"
    staged = f"{run}/staging/obj1"
    await ops.put(staged, b"payload")
    etag = await ops.put(name, authority("c0", []))
    lease = await ops.acquire(name)
    physical = await ops.list_names(f"{run}/staging/")
    rec.expect("staged-object-physically-listable", "True", str(staged in physical))
    data, _ = await ops.read(name)
    rec.expect(
        "staged-object-not-in-manifest-before-publish",
        "False",
        str(staged in json.loads(data)["manifest"]),
    )
    await ops.put(name, authority("c1", [staged]), lease=lease.id, etag=etag)
    data, _ = await ops.read(name)
    rec.expect(
        "staged-object-visible-only-after-publish",
        "True",
        str(staged in json.loads(data)["manifest"]),
    )


async def block_upload_conditions(ops: Ops, rec: Recorder, run: str) -> None:
    name = f"{run}/blocks"
    etag = await ops.put(name, b"v0")  # single Put Blob creates the base blob
    lease = await ops.acquire(name)
    block = "YmxvY2stMDAx"  # base64("block-001")
    _, unleased = await attempt(ops.stage_block(name, block, b"staged-bytes"))
    rec.expect("stage-block-on-leased-blob-without-lease", "412/LeaseIdMissing", outcome(unleased))
    await ops.stage_block(name, block, b"staged-bytes", lease=lease.id)
    data, _ = await ops.read(name)
    rec.expect("uncommitted-block-invisible", "v0", data.decode())
    _, wrong = await attempt(ops.commit_blocks(name, [block], lease=str(uuid.uuid4()), etag=etag))
    rec.expect("block-commit-wrong-lease", "412/LeaseIdMismatchWithBlobOperation", outcome(wrong))
    _, stale = await attempt(ops.commit_blocks(name, [block], lease=lease.id, etag='"0x0"'))
    rec.expect("block-commit-stale-etag", "412/ConditionNotMet", outcome(stale))
    _, good = await attempt(ops.commit_blocks(name, [block], lease=lease.id, etag=etag))
    rec.expect("block-commit-with-lease-and-etag", "ok", outcome(good))
    data, _ = await ops.read(name)
    rec.expect("committed-block-visible", "staged-bytes", data.decode())
    _, put_stale = await attempt(ops.put(name, b"v1", lease=lease.id, etag=etag))
    rec.expect(
        "single-put-stale-etag-after-block-commit", "412/ConditionNotMet", outcome(put_stale)
    )


SCENARIOS: tuple[Scenario, ...] = (
    active_lease_and_current_etag,
    stale_etag,
    missing_or_wrong_lease,
    lease_on_missing_blob,
    expired_lease_and_renewal,
    break_and_successor,
    delayed_stale_writer,
    lost_response_and_retry,
    staged_visibility,
    block_upload_conditions,
)


def redact(account: str) -> str:
    return f"acct-{hashlib.sha256(account.encode()).hexdigest()[:8]}"


def account_name(connection: str) -> str:
    for part in connection.split(";"):
        if part.startswith("AccountName="):
            return part.removeprefix("AccountName=")
    raise SystemExit("connection string has no AccountName")


def url_account_name(account_url: str) -> str:
    """Return the account name of a canonical Blob endpoint, or refuse the URL."""
    refusal = "AZURE_STORAGE_ACCOUNT_URL must be https://<account>.blob.core.windows.net"
    try:
        parsed = urlparse(account_url)
        port = parsed.port
    except ValueError:
        raise SystemExit(refusal) from None
    host = parsed.hostname or ""
    name = host.removesuffix(".blob.core.windows.net")
    if (
        parsed.scheme != "https"
        or name == host
        or not re.fullmatch(r"[a-z0-9]{3,24}", name)
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.path not in ("", "/")
        or "?" in account_url
        or "#" in account_url
    ):
        raise SystemExit(refusal)
    return name


async def run_mode(mode: str, auth: Auth, target: str, report: Report, budget: Budget) -> None:
    run = f"p{uuid.uuid4().hex[:10]}"
    container = f"fencing-probe-{mode}-{uuid.uuid4().hex[:8]}"
    ops = Ops(mode, auth, container, budget)
    rec = Recorder(report, mode, target)
    created = False
    try:
        await ops.create_container({"owner": f"fencing-probe-{run}", "purpose": "issue-1098"})
        created = True
        for scenario in SCENARIOS:
            try:
                await scenario(ops, rec, run)
            except SystemExit:
                raise
            except Exception as exc:  # a crashed scenario is evidence, keep going
                report.checks.append(
                    Check(
                        scenario.__name__,
                        mode,
                        "completes",
                        type(exc).__name__,
                        "FAIL",
                        str(exc)[:200],
                    )
                )
    finally:
        try:
            if created:  # only a container this run is known to have created
                await attempt(ops.delete_container())
        finally:
            await ops.close()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--target", choices=("azurite", "azure"), required=True)
    parser.add_argument("--confirm-account", help="required for --target azure")
    parser.add_argument("--report", help="write the JSON report here")
    parser.add_argument("--max-seconds", type=int, default=900)
    parser.add_argument("--max-operations", type=int, default=2000)
    args = parser.parse_args(argv)
    if not 0 < args.max_seconds <= MAX_SECONDS_CEILING:
        parser.error(f"--max-seconds must be within 1..{MAX_SECONDS_CEILING}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.target == "azurite":
        auth = Auth(connection=AZURITE_CONNECTION)
        name = account_name(AZURITE_CONNECTION)
    else:
        account_url = os.environ.get("AZURE_STORAGE_ACCOUNT_URL", "")
        connection = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "")
        # Microsoft Entra ID is preferred; the account URL wins when both are set.
        auth = Auth(account_url=account_url) if account_url else Auth(connection=connection)
        name = (
            url_account_name(account_url)
            if account_url
            else account_name(connection)
            if connection
            else ""
        )
        if (
            os.environ.get("FENCING_PROBE_ACK") != "I-HAVE-APPROVAL"
            or not name
            or args.confirm_account != name
        ):
            print(
                "refused: the azure target needs AZURE_STORAGE_ACCOUNT_URL (Microsoft Entra ID) "
                "or AZURE_STORAGE_CONNECTION_STRING, FENCING_PROBE_ACK=I-HAVE-APPROVAL and "
                "--confirm-account <account name>",
                file=sys.stderr,
            )
            return 2
    import azure.core
    import azure.storage.blob as blob_sdk

    report = Report(
        target=args.target,
        service_semantics_proven=False,
        versions={
            "python": platform.python_version(),
            "azure-storage-blob": blob_sdk.__version__,
            "azure-core": azure.core.__version__,
            "rest-api-version": API_VERSION,
            "azurite": AZURITE_VERSION if args.target == "azurite" else "n/a",
        },
        account=redact(name),
    )
    budget = Budget(args.max_seconds, args.max_operations)
    for mode in ("sync", "async"):
        asyncio.run(run_mode(mode, auth, args.target, report, budget))
    failed = [c for c in report.checks if c.status == "FAIL"]
    report.service_semantics_proven = args.target == "azure" and not failed
    payload = json.dumps(asdict(report), indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
    counts: dict[str, int] = {}
    for check in report.checks:
        counts[check.status] = counts.get(check.status, 0) + 1
    print(
        f"target={report.target} service_semantics_proven={report.service_semantics_proven} "
        f"checks={len(report.checks)} {counts}"
    )
    for check in report.checks:
        if check.status != "PASS":
            print(
                f"  {check.status}: [{check.client}] {check.id}: "
                f"expected {check.expected!r}, observed {check.observed!r}"
            )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
