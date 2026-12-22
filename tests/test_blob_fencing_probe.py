"""Offline checks for the blob fencing probe's endpoint validation and cleanup."""

from __future__ import annotations

import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

pytest.importorskip("azure.storage.blob")

_PATH = Path(__file__).resolve().parents[1] / "tools" / "blob_fencing_probe.py"
_SPEC = spec_from_file_location("blob_fencing_probe", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
probe = module_from_spec(_SPEC)
sys.modules[_SPEC.name] = probe
_SPEC.loader.exec_module(probe)


@pytest.mark.parametrize(
    "url",
    [
        "https://acct1.blob.core.windows.net",
        "https://acct1.blob.core.windows.net/",
        "https://acct1.blob.core.windows.net:443",
    ],
)
def test_canonical_account_url_is_accepted(url: str) -> None:
    assert probe.url_account_name(url) == "acct1"


@pytest.mark.parametrize(
    "url",
    [
        "http://acct1.blob.core.windows.net",
        "https://acct1.blob.core.windows.net.example.com",
        "https://a.acct1.blob.core.windows.net",
        "https://ab.blob.core.windows.net",
        "https://user@acct1.blob.core.windows.net",
        "https://acct1.blob.core.windows.net:8443",
        "https://acct1.blob.core.windows.net:port",
        "https://acct1.blob.core.windows.net/container",
        "https://acct1.blob.core.windows.net?sig=x",
        "https://acct1.blob.core.windows.net#x",
    ],
)
def test_other_account_urls_are_refused(url: str) -> None:
    with pytest.raises(SystemExit):
        probe.url_account_name(url)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_failed_container_create_closes_without_deleting(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    close = AsyncMock()
    delete = AsyncMock()
    monkeypatch.setattr(probe.Ops, "__init__", lambda self, *a: None)
    monkeypatch.setattr(probe.Ops, "create_container", AsyncMock(side_effect=RuntimeError("no")))
    monkeypatch.setattr(probe.Ops, "delete_container", delete)
    monkeypatch.setattr(probe.Ops, "close", close)
    report: Any = None

    with pytest.raises(RuntimeError, match="no"):
        asyncio.run(probe.run_mode(mode, probe.Auth(), "azurite", report, probe.Budget(1, 1)))

    close.assert_awaited_once()
    delete.assert_not_called()


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_credential_is_closed_when_service_close_fails(mode: str) -> None:
    mock = AsyncMock if mode == "async" else Mock
    ops = probe.Ops.__new__(probe.Ops)
    ops.mode = mode
    ops._service = type("Service", (), {})()
    ops._service.close = mock(side_effect=RuntimeError("close failed"))
    ops._credential = type("Credential", (), {})()
    ops._credential.close = mock()

    with pytest.raises(RuntimeError, match="close failed"):
        asyncio.run(ops.close())

    ops._credential.close.assert_called_once()
