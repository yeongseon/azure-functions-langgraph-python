"""Unit tests for AzureBlobCheckpointSaver."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
import importlib
from itertools import count
import json
import re
import sys
import types
from typing import Any, Literal, Protocol, cast
from urllib.parse import quote

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata
from langgraph.checkpoint.serde.types import ERROR, INTERRUPT

pytest = cast(Any, importlib.import_module("pytest"))


class MatchConditions(Enum):
    IfNotModified = 2


class ResourceModifiedError(Exception):
    def __init__(self, message: str, *, status_code: int = 412) -> None:
        super().__init__(message)
        self.status_code = status_code


def install_hint_sdk(core: types.ModuleType, exceptions: types.ModuleType) -> types.ModuleType:
    setattr(core, "MatchConditions", MatchConditions)
    setattr(exceptions, "ResourceModifiedError", ResourceModifiedError)
    setattr(exceptions, "HttpResponseError", ResourceModifiedError)
    return core


class _CheckpointSaverProtocol(Protocol):
    def _upload_blob(
        self, path: str, data: bytes, metadata: dict[str, str], **kwargs: Any
    ) -> str: ...

    def get_next_version(self, current: str | None, channel: None) -> str: ...

    def get_tuple(self, config: RunnableConfig) -> Any: ...

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[Any]: ...

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: dict[str, str | int | float],
    ) -> RunnableConfig: ...

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None: ...

    def delete_thread(self, thread_id: str) -> None: ...

    def delete_checkpoints_before(
        self,
        thread_id: str,
        *,
        before_checkpoint_id: str,
        checkpoint_ns: str | None = None,
    ) -> int: ...

    def delete_old_checkpoints(
        self,
        thread_id: str,
        *,
        keep_last: int = 20,
        checkpoint_ns: str | None = None,
    ) -> int: ...

    def collect_orphaned_values(
        self,
        thread_id: str,
        *,
        checkpoint_ns: str | None = None,
        dry_run: bool = True,
        grace_period_seconds: int = 300,
    ) -> Any: ...


class FakeResourceNotFoundError(Exception):
    """Raised when a mock blob is not present."""


class FakeResourceExistsError(Exception):
    """Raised by a create-only upload (``overwrite=False``) onto an existing mock blob."""


_DEFAULT_BLOB_LAST_MODIFIED = datetime(2020, 1, 1, tzinfo=UTC)
_ETAGS = count()


@dataclass
class _BlobRecord:
    data: bytes
    metadata: dict[str, str]
    last_modified: datetime = field(default=_DEFAULT_BLOB_LAST_MODIFIED)
    etag: str = field(default_factory=lambda: str(next(_ETAGS)))


@dataclass
class _BlobItem:
    name: str
    last_modified: datetime | None = None


class _MockDownloadStream:
    """Mirrors ``StorageStreamDownloader``: ``properties.metadata`` comes with the body."""

    def __init__(self, data: bytes, metadata: dict[str, str], etag: str = "fixture") -> None:
        self._data = data
        self.properties = _MockBlobProperties(dict(metadata), etag)

    def readall(self) -> bytes:
        return self._data


class _MockBlobProperties:
    def __init__(self, metadata: dict[str, str], etag: str = "fixture") -> None:
        self.metadata: dict[str, str] | None = metadata
        self.etag = etag


class MockBlobClient:
    def __init__(self, container: MockContainerClient, blob_name: str) -> None:
        self._container = container
        self._blob_name = blob_name

    def upload_blob(
        self, data: bytes, metadata: dict[str, str], overwrite: bool, **kwargs: Any
    ) -> dict[str, str]:
        if not overwrite and self._blob_name in self._container.blobs:
            raise FakeResourceExistsError(self._blob_name)
        existing = self._container.blobs.get(self._blob_name)
        if "etag" in kwargs and (existing is None or kwargs["etag"] != existing.etag):
            from azure.core.exceptions import ResourceModifiedError

            raise ResourceModifiedError("hint changed", status_code=412)
        last_modified = (
            existing.last_modified if existing is not None else _DEFAULT_BLOB_LAST_MODIFIED
        )
        self._container.blobs[self._blob_name] = _BlobRecord(
            data=data, metadata=dict(metadata), last_modified=last_modified
        )
        return {"etag": self._container.blobs[self._blob_name].etag}

    def download_blob(self) -> _MockDownloadStream:
        record = self._container.blobs.get(self._blob_name)
        if record is None:
            raise FakeResourceNotFoundError(self._blob_name)
        return _MockDownloadStream(record.data, record.metadata, record.etag)

    def get_blob_properties(self) -> _MockBlobProperties:
        record = self._container.blobs.get(self._blob_name)
        if record is None:
            raise FakeResourceNotFoundError(self._blob_name)
        return _MockBlobProperties(metadata=dict(record.metadata))

    def delete_blob(self) -> None:
        if self._blob_name not in self._container.blobs:
            raise FakeResourceNotFoundError(self._blob_name)
        del self._container.blobs[self._blob_name]


class MockContainerClient:
    def __init__(self) -> None:
        self.blobs: dict[str, _BlobRecord] = {}

    def get_blob_client(self, blob: str) -> MockBlobClient:
        return MockBlobClient(self, blob)

    def list_blobs(self, name_starts_with: str = "") -> list[_BlobItem]:
        return [
            _BlobItem(name=name, last_modified=record.last_modified)
            for name, record in sorted(self.blobs.items())
            if name.startswith(name_starts_with)
        ]


class _AsyncMockDownloadStream:
    def __init__(self, data: bytes, metadata: dict[str, str], etag: str = "fixture") -> None:
        self._data = data
        self.properties = _MockBlobProperties(dict(metadata), etag)

    async def readall(self) -> bytes:
        return self._data


class AsyncMockBlobClient:
    def __init__(self, container: MockContainerClient, blob_name: str) -> None:
        self._container = container
        self._blob_name = blob_name

    async def upload_blob(
        self, data: bytes, metadata: dict[str, str], overwrite: bool, **kwargs: Any
    ) -> dict[str, str]:
        return MockBlobClient(self._container, self._blob_name).upload_blob(
            data, metadata, overwrite, **kwargs
        )

    async def download_blob(self) -> _AsyncMockDownloadStream:
        record = self._container.blobs.get(self._blob_name)
        if record is None:
            raise FakeResourceNotFoundError(self._blob_name)
        return _AsyncMockDownloadStream(record.data, record.metadata, record.etag)

    async def get_blob_properties(self) -> _MockBlobProperties:
        record = self._container.blobs.get(self._blob_name)
        if record is None:
            raise FakeResourceNotFoundError(self._blob_name)
        return _MockBlobProperties(metadata=dict(record.metadata))

    async def delete_blob(self) -> None:
        if self._blob_name not in self._container.blobs:
            raise FakeResourceNotFoundError(self._blob_name)
        del self._container.blobs[self._blob_name]


class _AsyncBlobItemPaged:
    def __init__(self, items: list[_BlobItem]) -> None:
        self._items = items

    async def __aiter__(self) -> AsyncIterator[_BlobItem]:
        for item in self._items:
            yield item


class AsyncMockContainerClient:
    """Async mock backed by a (possibly shared) :class:`MockContainerClient`."""

    def __init__(self, backing: MockContainerClient | None = None) -> None:
        self._backing = backing if backing is not None else MockContainerClient()

    @property
    def blobs(self) -> dict[str, _BlobRecord]:
        return self._backing.blobs

    def get_blob_client(self, blob: str) -> AsyncMockBlobClient:
        return AsyncMockBlobClient(self._backing, blob)

    async def list_blobs(self, name_starts_with: str = "") -> AsyncIterator[_BlobItem]:
        for name, record in sorted(self._backing.blobs.items()):
            if name.startswith(name_starts_with):
                yield _BlobItem(name=name, last_modified=record.last_modified)


@pytest.fixture(autouse=True)  # type: ignore[untyped-decorator]
def _install_fake_azure_modules(monkeypatch: Any) -> None:
    azure_mod = types.ModuleType("azure")
    azure_storage_mod = types.ModuleType("azure.storage")
    azure_blob_mod = types.ModuleType("azure.storage.blob")
    setattr(azure_blob_mod, "ContainerClient", MockContainerClient)
    azure_blob_aio_mod = types.ModuleType("azure.storage.blob.aio")
    setattr(azure_blob_aio_mod, "ContainerClient", AsyncMockContainerClient)
    setattr(azure_blob_mod, "aio", azure_blob_aio_mod)
    setattr(azure_blob_mod, "ContainerClient", MockContainerClient)

    azure_core_mod = types.ModuleType("azure.core")
    azure_core_exceptions_mod = types.ModuleType("azure.core.exceptions")
    setattr(azure_core_exceptions_mod, "ResourceNotFoundError", FakeResourceNotFoundError)
    setattr(azure_core_exceptions_mod, "ResourceExistsError", FakeResourceExistsError)
    install_hint_sdk(azure_core_mod, azure_core_exceptions_mod)

    monkeypatch.setitem(sys.modules, "azure", azure_mod)
    monkeypatch.setitem(sys.modules, "azure.storage", azure_storage_mod)
    monkeypatch.setitem(sys.modules, "azure.storage.blob", azure_blob_mod)
    monkeypatch.setitem(sys.modules, "azure.storage.blob.aio", azure_blob_aio_mod)
    monkeypatch.setitem(sys.modules, "azure.core", azure_core_mod)
    monkeypatch.setitem(sys.modules, "azure.core.exceptions", azure_core_exceptions_mod)


@pytest.fixture  # type: ignore[untyped-decorator]
def saver_and_container() -> tuple[_CheckpointSaverProtocol, MockContainerClient]:
    container = MockContainerClient()
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    saver = cast(_CheckpointSaverProtocol, saver_cls(container_client=container))
    return saver, container


@pytest.fixture  # type: ignore[untyped-decorator]
def async_saver_and_container() -> tuple[Any, MockContainerClient]:
    """Saver wired with both sync and aio clients over one shared store."""
    container = MockContainerClient()
    aio_container = AsyncMockContainerClient(backing=container)
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    saver = saver_cls(container_client=container, aio_container_client=aio_container)
    return saver, container


@pytest.fixture  # type: ignore[untyped-decorator]
def fallback_saver_and_container() -> tuple[Any, MockContainerClient]:
    """Saver with no aio client — async methods use the executor fallback."""
    container = MockContainerClient()
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    saver = saver_cls(container_client=container)
    return saver, container
    return saver, container


def _config(
    thread_id: str = "thread-1",
    checkpoint_ns: str = "",
    checkpoint_id: str | None = None,
) -> RunnableConfig:
    config: RunnableConfig = {
        "configurable": {
            "thread_id": thread_id,
            "checkpoint_ns": checkpoint_ns,
        }
    }
    if checkpoint_id is not None:
        config["configurable"]["checkpoint_id"] = checkpoint_id
    return config


def _checkpoint(
    checkpoint_id: str,
    *,
    channel_values: dict[str, Any] | None = None,
    channel_versions: dict[str, str | int | float] | None = None,
) -> Checkpoint:
    return {
        "v": 1,
        "id": checkpoint_id,
        "ts": "2026-01-01T00:00:00Z",
        "channel_values": channel_values or {},
        "channel_versions": channel_versions or {},
        "versions_seen": {},
        "updated_channels": None,
    }


def _metadata(
    *,
    source: Literal["input", "loop", "update", "fork"] = "loop",
    step: int = 1,
    run_id: str = "run-1",
) -> CheckpointMetadata:
    return {
        "source": source,
        "step": step,
        "run_id": run_id,
        "parents": {},
    }


def test_path_escaping(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="thread/a b", checkpoint_ns="ns/x y")
    checkpoint = _checkpoint(
        "cp/001",
        channel_values={"ch/name": "value"},
        channel_versions={"ch/name": "v/1"},
    )
    saver.put(cfg, checkpoint, _metadata(), {"ch/name": "v/1"})
    saver.put_writes(
        _config(thread_id="thread/a b", checkpoint_ns="ns/x y", checkpoint_id="cp/001"),
        [("result/channel", {"ok": True})],
        task_id="task/1",
    )

    escaped_thread = quote("thread/a b", safe="")
    escaped_ns = quote("ns/x y", safe="")
    escaped_checkpoint = quote("cp/001", safe="")
    escaped_channel = quote("ch/name", safe="")
    escaped_version = quote("v/1", safe="")
    escaped_task_id = quote("task/1", safe="")

    assert (
        f"threads/{escaped_thread}/ns/{escaped_ns}/checkpoints/{escaped_checkpoint}/checkpoint.bin"
    ) in container.blobs
    assert (
        f"threads/{escaped_thread}/ns/{escaped_ns}/values/{escaped_channel}/{escaped_version}.bin"
    ) in container.blobs
    assert (
        f"threads/{escaped_thread}/ns/{escaped_ns}/checkpoints/{escaped_checkpoint}/"
        f"writes/{escaped_task_id}/0.bin"
    ) in container.blobs


def test_get_next_version(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container

    # Exercise many random draws so a regression to the non-deterministic
    # zero-padded suffix (see #397) is caught reliably, not intermittently.
    previous = saver.get_next_version(None, None)
    assert re.fullmatch(r"\d{32}\.0\.\d+", previous) is not None
    for _ in range(1000):
        current = saver.get_next_version(previous, None)
        assert re.fullmatch(r"\d{32}\.0\.\d+", current) is not None
        assert int(current.split(".", maxsplit=1)[0]) == int(previous.split(".", maxsplit=1)[0]) + 1
        previous = current


def test_put_and_get_tuple(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="")
    checkpoint = _checkpoint(
        "cp-001",
        channel_values={"messages": ["hello"]},
        channel_versions={"messages": "v1"},
    )

    saved_config = saver.put(cfg, checkpoint, _metadata(), {"messages": "v1"})
    result = saver.get_tuple(saved_config)

    assert result is not None
    assert result.config == saved_config
    assert result.checkpoint["id"] == "cp-001"
    assert result.checkpoint["channel_values"] == {"messages": ["hello"]}
    assert result.metadata["run_id"] == "run-1"
    assert result.parent_config is None
    assert result.pending_writes == []


def test_legacy_stale_latest_json_recovers_committed_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")

    saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})
    saver.put(cfg, _checkpoint("cp-002"), _metadata(step=2), {})

    # Manually set latest.json to the OLDER checkpoint (simulating stale hint)
    latest_path = "threads/t-1/ns/ns/latest.json"
    container.get_blob_client(latest_path).upload_blob(
        json.dumps({"checkpoint_id": "cp-001"}).encode(),
        metadata={},
        overwrite=True,
    )

    result = saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns"))
    assert result is not None
    assert result.checkpoint["id"] == "cp-002"


def _assert_partial_checkpoint_write_keeps_last_committed_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
    monkeypatch: Any,
    failed_phase: str,
) -> None:
    # Given: one committed checkpoint and a deterministic failure in the next write phase
    saver, _ = saver_and_container
    cfg = _config(thread_id="fault-thread", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"messages": ["stable"]}),
        _metadata(step=1),
        {"messages": "v1"},
    )
    original_upload = saver._upload_blob

    def fail_selected_phase(path: str, data: bytes, metadata: dict[str, str], **kwargs: Any) -> str:
        is_selected = {
            "value": "/values/messages/v2.bin" in path,
            "metadata": path.endswith("/cp-002/metadata.bin"),
            "checkpoint": path.endswith("/cp-002/checkpoint.bin"),
        }[failed_phase]
        if is_selected:
            raise TimeoutError(path)
        return original_upload(path, data, metadata, **kwargs)

    monkeypatch.setattr(saver, "_upload_blob", fail_selected_phase)

    # When: the second checkpoint write fails before its commit completes
    with pytest.raises(TimeoutError):
        saver.put(
            cfg,
            _checkpoint("cp-002", channel_values={"messages": ["partial"]}),
            _metadata(step=2),
            {"messages": "v2"},
        )

    # Then: readers still observe the last committed checkpoint
    result = saver.get_tuple(cfg)
    assert result is not None
    assert result.checkpoint["id"] == "cp-001"


def test_value_write_failure_keeps_last_committed_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient], monkeypatch: Any
) -> None:
    """A partial value upload must never publish an uncommitted checkpoint in the fake store."""
    _assert_partial_checkpoint_write_keeps_last_committed_checkpoint(
        saver_and_container, monkeypatch, "value"
    )


def test_metadata_write_failure_keeps_last_committed_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient], monkeypatch: Any
) -> None:
    """Failed metadata upload must leave the previous committed checkpoint readable."""
    _assert_partial_checkpoint_write_keeps_last_committed_checkpoint(
        saver_and_container, monkeypatch, "metadata"
    )


def test_checkpoint_marker_failure_keeps_last_committed_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient], monkeypatch: Any
) -> None:
    """Uploaded values and metadata do not commit a checkpoint without its marker."""
    _assert_partial_checkpoint_write_keeps_last_committed_checkpoint(
        saver_and_container, monkeypatch, "checkpoint"
    )


def test_latest_hint_failure_preserves_committed_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
    monkeypatch: Any,
) -> None:
    """A failed latest hint must not hide a checkpoint whose commit marker succeeded."""
    # Given: a failure limited to the best-effort latest pointer write
    saver, _ = saver_and_container
    cfg = _config(thread_id="latest-fault", checkpoint_ns="ns")
    original_upload = saver._upload_blob

    def fail_latest(path: str, data: bytes, metadata: dict[str, str], **kwargs: Any) -> str:
        if path.endswith("latest.json") and json.loads(data).get("dirty") is not True:
            raise TimeoutError(path)
        return original_upload(path, data, metadata, **kwargs)

    monkeypatch.setattr(saver, "_upload_blob", fail_latest)

    # When: the checkpoint marker succeeds but latest.json fails
    with pytest.raises(TimeoutError):
        saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})

    # Then: prefix-scan fallback still returns the committed checkpoint
    result = saver.get_tuple(cfg)
    assert result is not None
    assert result.checkpoint["id"] == "cp-001"


def test_get_tuple_no_checkpoint_returns_none(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    assert saver.get_tuple(_config(thread_id="missing", checkpoint_ns="ns")) is None


def test_get_tuple_by_checkpoint_id(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})
    saver.put(cfg, _checkpoint("cp-002"), _metadata(step=2), {})

    result = saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001"))
    assert result is not None
    assert result.checkpoint["id"] == "cp-001"


def test_get_tuple_fallback_when_latest_missing(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})
    saver.put(cfg, _checkpoint("cp-002"), _metadata(step=2), {})
    del container.blobs["threads/t-1/ns/ns/latest.json"]

    result = saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns"))
    assert result is not None
    assert result.checkpoint["id"] == "cp-002"


def test_list_checkpoints(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})
    saver.put(cfg, _checkpoint("cp-002"), _metadata(step=2), {})
    saver.put(cfg, _checkpoint("cp-003"), _metadata(step=3), {})

    checkpoints = list(saver.list(_config(thread_id="t-1", checkpoint_ns="ns"), limit=2))
    assert [item.checkpoint["id"] for item in checkpoints] == ["cp-003", "cp-002"]


def test_list_without_namespace_spans_all_namespaces(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """Like upstream savers, an absent ``checkpoint_ns`` means every namespace."""
    saver, _ = saver_and_container
    saver.put(_config(thread_id="t-1"), _checkpoint("cp-001"), _metadata(step=1), {})
    saver.put(
        _config(thread_id="t-1", checkpoint_ns="sub"), _checkpoint("cp-002"), _metadata(step=2), {}
    )

    unscoped: RunnableConfig = {"configurable": {"thread_id": "t-1"}}
    assert {item.checkpoint["id"] for item in saver.list(unscoped)} == {"cp-001", "cp-002"}
    root_only = list(saver.list(_config(thread_id="t-1", checkpoint_ns="")))
    assert [item.checkpoint["id"] for item in root_only] == ["cp-001"]


def test_list_with_before_filter(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})
    saver.put(cfg, _checkpoint("cp-002"), _metadata(step=2), {})
    saver.put(cfg, _checkpoint("cp-003"), _metadata(step=3), {})

    checkpoints = list(
        saver.list(
            _config(thread_id="t-1", checkpoint_ns="ns"),
            before=_config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-003"),
        )
    )
    assert [item.checkpoint["id"] for item in checkpoints] == ["cp-002", "cp-001"]


def test_list_with_metadata_filter(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(run_id="run-1"), {})
    saver.put(cfg, _checkpoint("cp-002"), _metadata(run_id="run-2"), {})

    checkpoints = list(
        saver.list(_config(thread_id="t-1", checkpoint_ns="ns"), filter={"run_id": "run-2"})
    )
    assert [item.checkpoint["id"] for item in checkpoints] == ["cp-002"]


def test_put_writes_and_retrieve(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})

    write_config = _config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001")
    saver.put_writes(write_config, [("alpha", 1), ("beta", 2)], task_id="task-1")

    result = saver.get_tuple(write_config)
    assert result is not None
    assert result.pending_writes == [("task-1", "alpha", 1), ("task-1", "beta", 2)]


def test_put_writes_dedup(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})

    write_config = _config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001")
    writes = [("alpha", 1), ("beta", 2)]
    saver.put_writes(write_config, writes, task_id="task-1")
    saver.put_writes(write_config, writes, task_id="task-1")

    result = saver.get_tuple(write_config)
    assert result is not None
    assert result.pending_writes == [("task-1", "alpha", 1), ("task-1", "beta", 2)]


def test_put_writes_special_types(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})

    write_config = _config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001")
    saver.put_writes(write_config, [(ERROR, "err"), (INTERRUPT, "stop")], task_id="task-1")

    blob_names = set(container.blobs)
    assert "threads/t-1/ns/ns/checkpoints/cp-001/writes/task-1/-1.bin" in blob_names
    assert "threads/t-1/ns/ns/checkpoints/cp-001/writes/task-1/-3.bin" in blob_names

    result = saver.get_tuple(write_config)
    assert result is not None
    assert {(task, channel, value) for task, channel, value in result.pending_writes or []} == {
        ("task-1", ERROR, "err"),
        ("task-1", INTERRUPT, "stop"),
    }


def test_delete_thread(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    saver.put(_config(thread_id="t-1", checkpoint_ns="ns"), _checkpoint("cp-001"), _metadata(), {})
    saver.put(_config(thread_id="t-2", checkpoint_ns="ns"), _checkpoint("cp-001"), _metadata(), {})

    saver.delete_thread("t-1")

    assert saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns")) is None
    assert saver.get_tuple(_config(thread_id="t-2", checkpoint_ns="ns")) is not None
    assert all(not name.startswith("threads/t-1/") for name in container.blobs)


def _put_sequence(
    saver: _CheckpointSaverProtocol,
    *,
    thread_id: str,
    checkpoint_ns: str,
    checkpoint_ids: Sequence[str],
) -> None:
    for step, cid in enumerate(checkpoint_ids, start=1):
        saver.put(
            _config(thread_id=thread_id, checkpoint_ns=checkpoint_ns),
            _checkpoint(cid),
            _metadata(step=step),
            {},
        )


def test_delete_old_checkpoints_keeps_last_n(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    _put_sequence(
        saver,
        thread_id="t-1",
        checkpoint_ns="ns",
        checkpoint_ids=["cp-001", "cp-002", "cp-003", "cp-004", "cp-005"],
    )

    deleted = saver.delete_old_checkpoints("t-1", keep_last=2, checkpoint_ns="ns")

    assert deleted == 3
    remaining_checkpoint_blobs = sorted(
        name
        for name in container.blobs
        if name.startswith("threads/t-1/ns/ns/checkpoints/") and name.endswith("/checkpoint.bin")
    )
    assert remaining_checkpoint_blobs == [
        "threads/t-1/ns/ns/checkpoints/cp-004/checkpoint.bin",
        "threads/t-1/ns/ns/checkpoints/cp-005/checkpoint.bin",
    ]
    assert "threads/t-1/ns/ns/latest.json" in container.blobs


def test_delete_old_checkpoints_preserves_values_and_latest_pointer(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )

    deleted = saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    assert deleted == 1

    value_blobs = sorted(name for name in container.blobs if "/values/k/" in name)
    assert value_blobs == [
        "threads/t-1/ns/ns/values/k/v1.bin",
        "threads/t-1/ns/ns/values/k/v2.bin",
    ]
    latest = saver.get_tuple(cfg)
    assert latest is not None
    assert latest.checkpoint["id"] == "cp-002"


def test_delete_old_checkpoints_sweeps_all_namespaces(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    _put_sequence(
        saver,
        thread_id="t-1",
        checkpoint_ns="ns-a",
        checkpoint_ids=["cp-001", "cp-002", "cp-003"],
    )
    _put_sequence(
        saver,
        thread_id="t-1",
        checkpoint_ns="ns-b",
        checkpoint_ids=["cp-001", "cp-002"],
    )

    deleted = saver.delete_old_checkpoints("t-1", keep_last=1)

    assert deleted == 3


def test_delete_old_checkpoints_rejects_negative_keep_last(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    with pytest.raises(ValueError):
        saver.delete_old_checkpoints("t-1", keep_last=-1)


def test_delete_checkpoints_before_strict_cutoff(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    _put_sequence(
        saver,
        thread_id="t-1",
        checkpoint_ns="ns",
        checkpoint_ids=["cp-001", "cp-002", "cp-003"],
    )

    deleted = saver.delete_checkpoints_before(
        "t-1", before_checkpoint_id="cp-002", checkpoint_ns="ns"
    )

    assert deleted == 1
    remaining_checkpoint_blobs = sorted(
        name
        for name in container.blobs
        if name.startswith("threads/t-1/ns/ns/checkpoints/") and name.endswith("/checkpoint.bin")
    )
    assert remaining_checkpoint_blobs == [
        "threads/t-1/ns/ns/checkpoints/cp-002/checkpoint.bin",
        "threads/t-1/ns/ns/checkpoints/cp-003/checkpoint.bin",
    ]


def test_channel_value_dedup(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")

    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"count": 1}, channel_versions={"count": "v1"}),
        _metadata(step=1),
        {"count": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"count": 1}, channel_versions={"count": "v1"}),
        _metadata(step=2),
        {"count": "v1"},
    )

    value_blobs = [name for name in container.blobs if "/values/count/v1.bin" in name]
    assert len(value_blobs) == 1


def test_empty_checkpoint_ns(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    cfg: RunnableConfig = {
        "configurable": {
            "thread_id": "thread-default-ns",
        }
    }

    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})
    result = saver.get_tuple(cfg)

    assert result is not None
    assert result.config["configurable"]["checkpoint_ns"] == ""
    assert result.checkpoint["id"] == "cp-001"


def test_special_chars_in_ids(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="thread/한 글 🚀", checkpoint_ns="name/space")
    checkpoint = _checkpoint(
        "cp/한글 1",
        channel_values={"messages": ["ok"]},
        channel_versions={"messages": "v/1"},
    )

    saved_config = saver.put(cfg, checkpoint, _metadata(), {"messages": "v/1"})
    result = saver.get_tuple(saved_config)

    assert result is not None
    assert result.checkpoint["id"] == "cp/한글 1"
    assert result.checkpoint["channel_values"] == {"messages": ["ok"]}
    assert any("%ED%95%9C" in blob_name for blob_name in container.blobs)


@pytest.mark.parametrize("segment", [".", ".."])  # type: ignore[untyped-decorator]
def test_dot_segment_ids_never_form_a_dot_path_segment(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
    segment: str,
) -> None:
    """A '.' or '..' id must not become a literal path segment.

    Blob URLs are normalized before signing, so a literal dot segment resolves to
    another blob (or fails authentication on the service) instead of its own.
    """
    saver, container = saver_and_container
    cfg = _config(thread_id=segment, checkpoint_ns=segment)
    checkpoint = _checkpoint(
        segment, channel_values={segment: "v"}, channel_versions={segment: segment}
    )

    saved_config = saver.put(cfg, checkpoint, _metadata(), {segment: segment})
    saver.put_writes(saved_config, [(segment, 1)], segment)
    result = saver.get_tuple(cfg)

    assert result is not None
    assert result.checkpoint["id"] == segment
    assert result.checkpoint["channel_values"] == {segment: "v"}
    assert result.pending_writes == [(segment, segment, 1)]
    assert all(segment not in name.split("/") for name in container.blobs)
    listed = saver.list({"configurable": {"thread_id": segment}})
    assert [t.checkpoint["id"] for t in listed] == [segment]


def test_unicode_parent_id_in_metadata(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """parent_id containing Unicode is safely URL-encoded in blob metadata."""
    saver, container = saver_and_container
    parent_cfg = _config(thread_id="t-1", checkpoint_ns="", checkpoint_id="parent/한글")
    child_checkpoint = _checkpoint("child-001")
    saver.put(parent_cfg, child_checkpoint, _metadata(), {})

    # Verify the checkpoint blob metadata has URL-encoded parent_id
    cp_blob_path = "threads/t-1/ns//checkpoints/child-001/checkpoint.bin"
    record = container.blobs.get(cp_blob_path)
    assert record is not None
    assert record.metadata["parent_id"] == quote("parent/한글", safe="")

    # get_tuple should decode it back correctly
    result = saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="", checkpoint_id="child-001"))
    assert result is not None
    assert result.parent_config is not None
    assert result.parent_config["configurable"]["checkpoint_id"] == "parent/한글"


def test_unicode_channel_and_task_id_in_writes(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """channel and task_id containing Unicode are URL-encoded in write blob metadata."""
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})

    write_cfg = _config(thread_id="t-1", checkpoint_ns="", checkpoint_id="cp-001")
    saver.put_writes(write_cfg, [("결과/채널", {"ok": True})], task_id="작업/1")

    # Verify metadata values are URL-encoded (ASCII-safe)
    write_blobs = [
        (name, rec)
        for name, rec in container.blobs.items()
        if "/writes/" in name and name.endswith(".bin")
    ]
    assert len(write_blobs) == 1
    _, write_rec = write_blobs[0]
    assert write_rec.metadata["channel"] == quote("결과/채널", safe="")
    assert write_rec.metadata["task_id"] == quote("작업/1", safe="")

    # get_tuple should decode them back correctly
    result = saver.get_tuple(write_cfg)
    assert result is not None
    assert len(result.pending_writes) == 1
    task_id_out, channel_out, value_out = result.pending_writes[0]
    assert task_id_out == "작업/1"
    assert channel_out == "결과/채널"
    assert value_out == {"ok": True}


def test_latest_json_monotonic_write(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """latest.json is only updated when the new checkpoint_id >= the current one."""
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")

    # Write cp-002 first (latest.json = cp-002)
    saver.put(cfg, _checkpoint("cp-002"), _metadata(step=2), {})
    latest_path = "threads/t-1/ns/ns/latest.json"
    latest_data = json.loads(container.blobs[latest_path].data.decode())
    assert latest_data["checkpoint_id"] == "cp-002"

    # Write cp-001 (older) — latest.json should NOT be downgraded
    saver.put(cfg, _checkpoint("cp-001"), _metadata(step=1), {})
    latest_data = json.loads(container.blobs[latest_path].data.decode())
    assert latest_data["checkpoint_id"] == "cp-002"  # Still cp-002, not cp-001


def _value_blob_paths(container: MockContainerClient) -> list[str]:
    return sorted(name for name in container.blobs if "/values/" in name)


def test_collect_orphaned_values_no_orphans_when_single_checkpoint(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )

    before = _value_blob_paths(container)
    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)
    after = _value_blob_paths(container)

    assert result.dry_run is False
    assert result.would_delete == []
    assert result.deleted == []
    assert result.skipped_namespaces == []
    assert before == after


def test_collect_orphaned_values_preserves_shared_versions(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=2),
        {},
    )

    saver.delete_checkpoints_before("t-1", before_checkpoint_id="cp-002", checkpoint_ns="ns")

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert result.would_delete == []
    assert result.deleted == []
    assert "threads/t-1/ns/ns/values/k/v1.bin" in container.blobs


def test_collect_orphaned_values_collects_orphans(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )

    deleted_count = saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    assert deleted_count == 1

    pre_paths = _value_blob_paths(container)
    assert "threads/t-1/ns/ns/values/k/v1.bin" in pre_paths
    assert "threads/t-1/ns/ns/values/k/v2.bin" in pre_paths

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert result.would_delete == ["threads/t-1/ns/ns/values/k/v1.bin"]
    assert result.deleted == ["threads/t-1/ns/ns/values/k/v1.bin"]
    assert "threads/t-1/ns/ns/values/k/v1.bin" not in container.blobs
    assert "threads/t-1/ns/ns/values/k/v2.bin" in container.blobs


def test_collect_orphaned_values_dry_run_does_not_delete(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")

    blobs_before = dict(container.blobs)

    dry_result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=True)

    assert dry_result.dry_run is True
    assert dry_result.would_delete == ["threads/t-1/ns/ns/values/k/v1.bin"]
    assert dry_result.deleted == []
    assert container.blobs == blobs_before

    real_result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)
    assert real_result.deleted == dry_result.would_delete


def test_collect_orphaned_values_skips_namespace_without_latest(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")

    del container.blobs["threads/t-1/ns/ns/latest.json"]

    blobs_before = dict(container.blobs)
    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert result.skipped_namespaces == [("t-1", "ns")]
    assert result.would_delete == []
    assert result.deleted == []
    assert container.blobs == blobs_before


def test_collect_orphaned_values_concurrent_write_protects_blob(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """Concurrent checkpoint write that references a candidate version
    must protect the blob even after it appeared in the snapshot."""
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")

    original_collect = cast(Any, saver)._collect_retained_versions
    call_count = {"n": 0}

    def patched(thread_id: str, checkpoint_ns: str) -> set[tuple[str, str]] | None:
        retained: set[tuple[str, str]] | None = original_collect(thread_id, checkpoint_ns)
        if call_count["n"] == 1:
            saver.put(
                cfg,
                _checkpoint(
                    "cp-003",
                    channel_values={"k": 1},
                    channel_versions={"k": "v1"},
                ),
                _metadata(step=3),
                {},
            )
            retained = original_collect(thread_id, checkpoint_ns)
        call_count["n"] += 1
        return retained

    cast(Any, saver)._collect_retained_versions = patched

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert "threads/t-1/ns/ns/values/k/v1.bin" in result.would_delete
    assert result.deleted == []
    assert "threads/t-1/ns/ns/values/k/v1.bin" in container.blobs


def test_collect_orphaned_values_sweeps_all_namespaces(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    for ns in ("ns-a", "ns-b"):
        cfg = _config(thread_id="t-1", checkpoint_ns=ns)
        saver.put(
            cfg,
            _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
            _metadata(step=1),
            {"k": "v1"},
        )
        saver.put(
            cfg,
            _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
            _metadata(step=2),
            {"k": "v2"},
        )
        saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns=ns)

    result = saver.collect_orphaned_values("t-1", dry_run=False)

    assert sorted(result.deleted) == [
        "threads/t-1/ns/ns-a/values/k/v1.bin",
        "threads/t-1/ns/ns-b/values/k/v1.bin",
    ]


def _backdate_value_blobs(container: MockContainerClient, when: datetime) -> None:
    """Backdate every values/* blob so the grace-period filter does not skip them.

    Tests that exercise the orphan-collection logic on freshly-written
    blobs need to opt out of the recent-write grace period; bulk-setting
    last_modified is the cleanest way to do that without plumbing a
    clock through every test fixture.
    """
    for name, record in container.blobs.items():
        if "/values/" in name:
            record.last_modified = when


def test_collect_orphaned_values_skips_recent_blobs_inside_grace_window(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    now = datetime.now(UTC)
    for record in container.blobs.values():
        record.last_modified = now

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert "threads/t-1/ns/ns/values/k/v1.bin" in result.skipped_recent
    assert result.would_delete == []
    assert result.deleted == []
    assert "threads/t-1/ns/ns/values/k/v1.bin" in container.blobs


def test_collect_orphaned_values_grace_period_zero_disables_recent_guard(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    now = datetime.now(UTC)
    for record in container.blobs.values():
        record.last_modified = now

    result = saver.collect_orphaned_values(
        "t-1", checkpoint_ns="ns", dry_run=False, grace_period_seconds=0
    )

    assert result.skipped_recent == []
    assert "threads/t-1/ns/ns/values/k/v1.bin" in result.deleted
    assert "threads/t-1/ns/ns/values/k/v1.bin" not in container.blobs


def test_collect_orphaned_values_treats_missing_last_modified_as_recent(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """A blob whose backend does not expose last_modified must not be
    deleted at the default grace period — fail safe rather than guess."""
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    original_list_blobs = container.list_blobs

    def list_without_timestamp(name_starts_with: str = "") -> list[_BlobItem]:
        return [
            _BlobItem(name=item.name, last_modified=None)
            for item in original_list_blobs(name_starts_with=name_starts_with)
        ]

    container.list_blobs = list_without_timestamp  # type: ignore[method-assign]

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert "threads/t-1/ns/ns/values/k/v1.bin" in result.skipped_recent
    assert result.deleted == []


def test_collect_orphaned_values_fails_closed_on_corrupt_survivor(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """A surviving checkpoint blob whose payload cannot be deserialized
    makes the survivor set untrustworthy — the entire namespace must be
    skipped rather than risk deleting still-referenced value blobs."""
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    _backdate_value_blobs(container, datetime(2020, 1, 1, tzinfo=UTC))
    surviving_checkpoint_blob = "threads/t-1/ns/ns/checkpoints/cp-002/checkpoint.bin"
    assert surviving_checkpoint_blob in container.blobs
    container.blobs[surviving_checkpoint_blob] = _BlobRecord(
        data=b"not-a-valid-msgpack-payload",
        metadata=dict(container.blobs[surviving_checkpoint_blob].metadata),
        last_modified=container.blobs[surviving_checkpoint_blob].last_modified,
    )

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert ("t-1", "ns") in result.skipped_namespaces
    assert result.deleted == []
    assert result.would_delete == []
    assert "threads/t-1/ns/ns/values/k/v1.bin" in container.blobs


def test_collect_orphaned_values_fails_closed_on_missing_serde_metadata(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    """When _download_typed_blob returns None for a listed survivor
    (e.g. serde_type metadata stripped by an out-of-band tool) the
    namespace must be skipped, not silently treated as 'no references'."""
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"k": 1}, channel_versions={"k": "v1"}),
        _metadata(step=1),
        {"k": "v1"},
    )
    saver.put(
        cfg,
        _checkpoint("cp-002", channel_values={"k": 2}, channel_versions={"k": "v2"}),
        _metadata(step=2),
        {"k": "v2"},
    )
    saver.delete_old_checkpoints("t-1", keep_last=1, checkpoint_ns="ns")
    _backdate_value_blobs(container, datetime(2020, 1, 1, tzinfo=UTC))
    surviving_checkpoint_blob = "threads/t-1/ns/ns/checkpoints/cp-002/checkpoint.bin"
    record = container.blobs[surviving_checkpoint_blob]
    stripped_metadata = {k: v for k, v in record.metadata.items() if k != "serde_type"}
    container.blobs[surviving_checkpoint_blob] = _BlobRecord(
        data=record.data,
        metadata=stripped_metadata,
        last_modified=record.last_modified,
    )

    result = saver.collect_orphaned_values("t-1", checkpoint_ns="ns", dry_run=False)

    assert ("t-1", "ns") in result.skipped_namespaces
    assert result.deleted == []
    assert "threads/t-1/ns/ns/values/k/v1.bin" in container.blobs


def test_collect_orphaned_values_result_dataclass_has_skipped_recent_field() -> None:
    """Public-API contract: callers depend on `skipped_recent` to audit
    deferred deletions; verify the field is exported and defaults empty."""
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    result_cls = getattr(module, "OrphanedValueCollectionResult")
    instance = result_cls(dry_run=True)
    assert hasattr(instance, "skipped_recent")
    assert instance.skipped_recent == []
    package_module = importlib.import_module("azure_functions_langgraph.checkpointers")
    assert getattr(package_module, "OrphanedValueCollectionResult") is result_cls


def test_init_raises_when_blob_dependency_missing(monkeypatch: Any) -> None:
    real_import = importlib.import_module

    def _raising(name: str) -> Any:
        if name == "azure.storage.blob":
            raise ImportError("missing")
        return real_import(name)

    monkeypatch.setattr(importlib, "import_module", _raising)
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    with pytest.raises(ImportError):
        saver_cls(container_client=object())


def test_init_raises_for_wrong_container_type() -> None:
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    with pytest.raises(TypeError):
        saver_cls(container_client=object())


def test_put_writes_requires_checkpoint_id(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    with pytest.raises(ValueError):
        saver.put_writes(_config(thread_id="t-1", checkpoint_ns="ns"), [("a", 1)], task_id="task-1")


def test_get_tuple_returns_none_when_metadata_missing(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})
    del container.blobs["threads/t-1/ns/ns/checkpoints/cp-001/metadata.bin"]
    assert (
        saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001"))
        is None
    )


def test_get_tuple_skips_missing_and_empty_channel_values(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(
        cfg,
        _checkpoint("cp-001", channel_values={"a": 1}, channel_versions={"a": "v1", "b": "v2"}),
        _metadata(),
        {"a": "v1", "b": "v2"},
    )
    del container.blobs["threads/t-1/ns/ns/values/a/v1.bin"]
    result = saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001"))
    assert result is not None
    assert result.checkpoint["channel_values"] == {}


def test_load_pending_writes_ignores_malformed_entries(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    cfg = _config(thread_id="t-1", checkpoint_ns="ns")
    saver.put(cfg, _checkpoint("cp-001"), _metadata(), {})
    write_cfg = _config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="cp-001")
    saver.put_writes(write_cfg, [("ok", 1)], task_id="task-1")

    container.get_blob_client("threads/t-1/ns/ns/checkpoints/cp-001/writes/task-only").upload_blob(
        b"x", metadata={"serde_type": "json"}, overwrite=True
    )
    container.get_blob_client(
        "threads/t-1/ns/ns/checkpoints/cp-001/writes/task-1/not-bin.txt"
    ).upload_blob(
        b"x", metadata={"serde_type": "json", "channel": quote("bad", safe="")}, overwrite=True
    )
    container.get_blob_client(
        "threads/t-1/ns/ns/checkpoints/cp-001/writes/task-1/no-int.bin"
    ).upload_blob(
        b"x", metadata={"serde_type": "json", "channel": quote("bad", safe="")}, overwrite=True
    )
    container.get_blob_client(
        "threads/t-1/ns/ns/checkpoints/cp-001/writes/task-2/2.bin"
    ).upload_blob(b"x", metadata={"serde_type": "json"}, overwrite=True)

    result = saver.get_tuple(write_cfg)
    assert result is not None
    assert result.pending_writes == [("task-1", "ok", 1)]


def test_list_checkpoint_ids_ignores_non_checkpoint_shape(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    container.get_blob_client("threads/t-1/ns/ns/checkpoints/not-a-checkpoint.bin").upload_blob(
        b"x", metadata={}, overwrite=True
    )
    assert list(saver.list(_config(thread_id="t-1", checkpoint_ns="ns"))) == []


def test_read_latest_checkpoint_id_malformed_payload_returns_none(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    latest_path = "threads/t-1/ns/ns/latest.json"
    container.get_blob_client(latest_path).upload_blob(b"not-json", metadata={}, overwrite=True)
    assert saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns")) is None


def test_config_helpers_require_configurable(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    with pytest.raises(ValueError):
        saver.get_tuple({})


def test_init_raises_when_azure_core_resource_not_found_missing(monkeypatch: Any) -> None:
    real_import = importlib.import_module

    def _patched(name: str) -> Any:
        if name == "azure.core.exceptions":
            return types.ModuleType("azure.core.exceptions")
        return real_import(name)

    monkeypatch.setattr(importlib, "import_module", _patched)
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    with pytest.raises(ImportError):
        saver_cls(container_client=MockContainerClient())


def test_get_next_version_accepts_int_current(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    version = cast(Any, saver).get_next_version(5, None)
    assert version.startswith("00000000000000000000000000000006.")


def test_get_tuple_by_checkpoint_id_returns_none_when_checkpoint_missing(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    assert (
        saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns", checkpoint_id="missing"))
        is None
    )


def test_list_without_config_discovers_threads_and_namespaces(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, _ = saver_and_container
    saver.put(
        _config(thread_id="t-1", checkpoint_ns="ns-a"), _checkpoint("cp-001"), _metadata(), {}
    )
    saver.put(
        _config(thread_id="t-2", checkpoint_ns="ns-b"), _checkpoint("cp-001"), _metadata(), {}
    )
    items = list(saver.list(None))
    assert len(items) == 2


def test_latest_json_non_dict_and_missing_id_return_none(
    saver_and_container: tuple[_CheckpointSaverProtocol, MockContainerClient],
) -> None:
    saver, container = saver_and_container
    latest_path = "threads/t-1/ns/ns/latest.json"
    container.get_blob_client(latest_path).upload_blob(b"[]", metadata={}, overwrite=True)
    assert saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns")) is None
    container.get_blob_client(latest_path).upload_blob(
        json.dumps({"checkpoint_id": 123}).encode(), metadata={}, overwrite=True
    )
    assert saver.get_tuple(_config(thread_id="t-1", checkpoint_ns="ns")) is None


# ---------------------------------------------------------------------------
# Upstream conformance suite (langgraph-checkpoint-conformance)
#
# Validates AzureBlobCheckpointSaver against LangGraph's official
# BaseCheckpointSaver storage contract, guarding against silent 1.x contract
# drift. The harness detects capabilities via async method overrides and
# drives the saver through its async API, so we expose thin async wrappers
# that forward to the sync implementation (the same pattern upstream
# InMemorySaver uses). The saver is backed by the in-process MockContainerClient
# above — no live Azure/Azurite needed. See issue #344.
# ---------------------------------------------------------------------------
# The conformance harness is an *optional* dev dependency. Import it defensively
# so that when it is absent only the conformance test below is skipped -- the
# many non-conformance AzureBlobCheckpointSaver tests earlier in this module
# still run (and still count toward coverage). See issue #344.
try:
    _conformance: Any = importlib.import_module("langgraph.checkpoint.conformance")
    _checkpointer_test = _conformance.checkpointer_test
    _validate = _conformance.validate
    _HAS_CONFORMANCE = True
except ImportError:  # pragma: no cover - exercised only without the optional dep
    _HAS_CONFORMANCE = False

    def _checkpointer_test(*args: Any, **kwargs: Any) -> Any:
        """No-op stand-in so the factory below still imports without the dep."""

        def _decorator(fn: Any) -> Any:
            return fn

        return _decorator

    async def _validate(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("langgraph-checkpoint-conformance not installed")


_azure_blob_saver_cls = getattr(
    importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob"),
    "AzureBlobCheckpointSaver",
)


class _AsyncConformanceSaver(_azure_blob_saver_cls):  # type: ignore[misc, valid-type]
    """Async wrappers forwarding to the sync AzureBlobCheckpointSaver methods.

    Present only so the conformance harness detects the base capabilities and
    exercises the real synchronous storage logic through its async entrypoints.
    """

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: Any,
    ) -> RunnableConfig:
        result: RunnableConfig = self.put(config, checkpoint, metadata, new_versions)
        return result

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path)

    async def aget_tuple(self, config: RunnableConfig) -> Any:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Any:
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def adelete_thread(self, thread_id: str) -> None:
        self.delete_thread(thread_id)


@_checkpointer_test(name="AzureBlobCheckpointSaver")  # type: ignore[untyped-decorator]
async def _azure_blob_conformance_factory() -> Any:
    yield _AsyncConformanceSaver(container_client=MockContainerClient())


@pytest.mark.skipif(  # type: ignore[untyped-decorator]
    not _HAS_CONFORMANCE,
    reason="langgraph-checkpoint-conformance not installed",
)
async def test_conformance_base_capabilities() -> None:
    """AzureBlobCheckpointSaver satisfies the upstream base storage contract."""
    report = await _validate(_azure_blob_conformance_factory)

    base_capabilities = ("put", "put_writes", "get_tuple", "list", "delete_thread")
    for cap in base_capabilities:
        result = report.results[cap]
        assert result.detected, f"base capability {cap!r} was not detected"
        assert result.passed, f"base capability {cap!r} failed conformance: {result.failures!r}"


# ---------------------------------------------------------------------------
# Native async API tests
# ---------------------------------------------------------------------------
async def _collect(aiter: Any) -> list[Any]:
    items = []
    async for item in aiter:
        items.append(item)
    return items


def test_aio_container_client_type_error() -> None:
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver_cls = getattr(module, "AzureBlobCheckpointSaver")
    with pytest.raises(TypeError, match="aio_container_client"):
        saver_cls(
            container_client=MockContainerClient(),
            aio_container_client=object(),
        )


async def test_aput_and_aget_tuple_native(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-async", checkpoint_ns="")
    checkpoint = _checkpoint(
        "cp-001",
        channel_values={"messages": ["hi"]},
        channel_versions={"messages": "v1"},
    )
    saved_config = await saver.aput(cfg, checkpoint, _metadata(), {"messages": "v1"})
    result = await saver.aget_tuple(saved_config)

    assert result is not None
    assert result.config == saved_config
    assert result.checkpoint["id"] == "cp-001"
    assert result.checkpoint["channel_values"] == {"messages": ["hi"]}
    assert result.metadata["run_id"] == "run-1"


async def test_aget_tuple_missing_returns_none(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    assert await saver.aget_tuple(_config(thread_id="nope")) is None


async def test_aget_tuple_by_explicit_checkpoint_id(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-id")
    checkpoint = _checkpoint(
        "cp-xyz",
        channel_values={"messages": ["a"]},
        channel_versions={"messages": "v1"},
    )
    await saver.aput(cfg, checkpoint, _metadata(), {"messages": "v1"})
    by_id = _config(thread_id="t-id", checkpoint_id="cp-xyz")
    result = await saver.aget_tuple(by_id)
    assert result is not None
    assert result.checkpoint["id"] == "cp-xyz"


async def test_aget_tuple_stale_hint_falls_back_to_scan(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, container = async_saver_and_container
    cfg = _config(thread_id="t-stale")
    await saver.aput(
        cfg,
        _checkpoint("cp-1", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
        _metadata(step=1),
        {"m": "v1"},
    )
    cfg2 = _config(thread_id="t-stale", checkpoint_id="cp-1")
    await saver.aput(
        cfg2,
        _checkpoint("cp-2", channel_versions={"m": "v2"}, channel_values={"m": [2]}),
        _metadata(step=2),
        {"m": "v2"},
    )
    # Corrupt the latest hint target: delete cp-2's commit marker so the hint
    # is stale and the scan must fall back to cp-1.
    marker = [n for n in container.blobs if n.endswith("cp-2/checkpoint.bin")]
    assert marker
    del container.blobs[marker[0]]

    result = await saver.aget_tuple(_config(thread_id="t-stale"))
    assert result is not None
    assert result.checkpoint["id"] == "cp-1"


async def test_aput_writes_and_pending_writes(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-w")
    await saver.aput(
        cfg,
        _checkpoint("cp-w", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
        _metadata(),
        {"m": "v1"},
    )
    write_cfg = _config(thread_id="t-w", checkpoint_id="cp-w")
    await saver.aput_writes(write_cfg, [("out", {"ok": True})], task_id="task-1")
    # Idempotent no-op re-write on same index is skipped.
    await saver.aput_writes(write_cfg, [("out", {"ok": True})], task_id="task-1")

    result = await saver.aget_tuple(write_cfg)
    assert result is not None
    assert ("task-1", "out", {"ok": True}) in result.pending_writes


async def test_aput_writes_requires_checkpoint_id(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    with pytest.raises(ValueError, match="checkpoint_id is required"):
        await saver.aput_writes(_config(thread_id="t"), [("c", 1)], task_id="tk")


async def test_aput_empty_channel_value(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-empty")
    # new_versions references a channel absent from channel_values -> 'empty'.
    await saver.aput(
        cfg,
        _checkpoint("cp-e", channel_versions={"m": "v1"}),
        _metadata(),
        {"m": "v1"},
    )
    result = await saver.aget_tuple(_config(thread_id="t-empty"))
    assert result is not None
    assert result.checkpoint["channel_values"] == {}


async def test_alist_native_filter_before_limit(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-list")
    prev = cfg
    for i in range(1, 4):
        prev = await saver.aput(
            prev,
            _checkpoint(
                f"cp-{i:03d}",
                channel_versions={"m": f"v{i}"},
                channel_values={"m": [i]},
            ),
            _metadata(step=i),
            {"m": f"v{i}"},
        )

    all_tuples = await _collect(saver.alist(_config(thread_id="t-list")))
    assert [t.checkpoint["id"] for t in all_tuples] == ["cp-003", "cp-002", "cp-001"]

    limited = await _collect(saver.alist(_config(thread_id="t-list"), limit=1))
    assert [t.checkpoint["id"] for t in limited] == ["cp-003"]

    before = await _collect(
        saver.alist(
            _config(thread_id="t-list"),
            before=_config(thread_id="t-list", checkpoint_id="cp-003"),
        )
    )
    assert [t.checkpoint["id"] for t in before] == ["cp-002", "cp-001"]

    filtered = await _collect(saver.alist(_config(thread_id="t-list"), filter={"step": 2}))
    assert [t.checkpoint["id"] for t in filtered] == ["cp-002"]


async def _assert_alist_namespace_scope(saver: Any) -> None:
    """Omitted ``checkpoint_ns`` spans every namespace; explicit ``""`` is root only."""
    await saver.aput(_config(thread_id="t-1"), _checkpoint("cp-001"), _metadata(step=1), {})
    await saver.aput(
        _config(thread_id="t-1", checkpoint_ns="sub"), _checkpoint("cp-002"), _metadata(step=2), {}
    )

    unscoped: RunnableConfig = {"configurable": {"thread_id": "t-1"}}
    spanning = await _collect(saver.alist(unscoped))
    assert {t.checkpoint["id"] for t in spanning} == {"cp-001", "cp-002"}
    root_only = await _collect(saver.alist(_config(thread_id="t-1", checkpoint_ns="")))
    assert [t.checkpoint["id"] for t in root_only] == ["cp-001"]


async def test_alist_namespace_scope_native_aio(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    await _assert_alist_namespace_scope(saver)


async def test_alist_namespace_scope_fallback(
    fallback_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = fallback_saver_and_container
    await _assert_alist_namespace_scope(saver)


async def test_alist_no_config_scans_all_threads(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    for thread in ("a", "b"):
        await saver.aput(
            _config(thread_id=thread),
            _checkpoint("cp-1", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
            _metadata(),
            {"m": "v1"},
        )
    tuples = await _collect(saver.alist(None))
    threads = {t.config["configurable"]["thread_id"] for t in tuples}
    assert threads == {"a", "b"}


async def test_cross_compat_sync_write_async_read(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-x1")
    checkpoint = _checkpoint(
        "cp-sync",
        channel_values={"messages": ["written-sync"]},
        channel_versions={"messages": "v1"},
    )
    saved = saver.put(cfg, checkpoint, _metadata(), {"messages": "v1"})
    saver.put_writes(
        _config(thread_id="t-x1", checkpoint_id="cp-sync"),
        [("out", {"n": 1})],
        task_id="tk",
    )

    result = await saver.aget_tuple(saved)
    assert result is not None
    assert result.checkpoint["channel_values"] == {"messages": ["written-sync"]}
    assert ("tk", "out", {"n": 1}) in result.pending_writes


async def test_cross_compat_async_write_sync_read(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    cfg = _config(thread_id="t-x2")
    checkpoint = _checkpoint(
        "cp-async",
        channel_values={"messages": ["written-async"]},
        channel_versions={"messages": "v1"},
    )
    saved = await saver.aput(cfg, checkpoint, _metadata(), {"messages": "v1"})
    await saver.aput_writes(
        _config(thread_id="t-x2", checkpoint_id="cp-async"),
        [("out", {"n": 2})],
        task_id="tk",
    )

    result = saver.get_tuple(saved)
    assert result is not None
    assert result.checkpoint["channel_values"] == {"messages": ["written-async"]}
    assert ("tk", "out", {"n": 2}) in result.pending_writes


async def test_async_fallback_runs_sync_and_warns_once(
    fallback_saver_and_container: tuple[Any, MockContainerClient],
    caplog: Any,
) -> None:
    saver, _ = fallback_saver_and_container
    cfg = _config(thread_id="t-fb")
    checkpoint = _checkpoint(
        "cp-fb",
        channel_values={"messages": ["fb"]},
        channel_versions={"messages": "v1"},
    )
    with caplog.at_level("WARNING"):
        saved = await saver.aput(cfg, checkpoint, _metadata(), {"messages": "v1"})
        result = await saver.aget_tuple(saved)
        await saver.aput_writes(
            _config(thread_id="t-fb", checkpoint_id="cp-fb"),
            [("out", 1)],
            task_id="tk",
        )
        listed = await _collect(saver.alist(_config(thread_id="t-fb")))

    assert result is not None
    assert result.checkpoint["channel_values"] == {"messages": ["fb"]}
    assert [t.checkpoint["id"] for t in listed] == ["cp-fb"]
    # Warning is emitted exactly once despite multiple async calls.
    fallback_warnings = [r for r in caplog.records if "aio_container_client" in r.getMessage()]
    assert len(fallback_warnings) == 1


async def test_aput_out_of_order_does_not_regress_latest(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, _ = async_saver_and_container
    # Write cp-2 first, then an older cp-1: latest.json must still point at cp-2.
    await saver.aput(
        _config(thread_id="t-ord"),
        _checkpoint("cp-2", channel_versions={"m": "v2"}, channel_values={"m": [2]}),
        _metadata(step=2),
        {"m": "v2"},
    )
    await saver.aput(
        _config(thread_id="t-ord"),
        _checkpoint("cp-1", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
        _metadata(step=1),
        {"m": "v1"},
    )
    result = await saver.aget_tuple(_config(thread_id="t-ord"))
    assert result is not None
    assert result.checkpoint["id"] == "cp-2"


async def test_aget_tuple_ignores_malformed_latest(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, container = async_saver_and_container
    await saver.aput(
        _config(thread_id="t-bad"),
        _checkpoint("cp-1", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
        _metadata(),
        {"m": "v1"},
    )
    latest = [n for n in container.blobs if n.endswith("latest.json")]
    assert latest
    container.blobs[latest[0]] = _BlobRecord(data=b"not-json", metadata={})
    # Malformed hint is ignored; authoritative scan still resolves cp-1.
    result = await saver.aget_tuple(_config(thread_id="t-bad"))
    assert result is not None
    assert result.checkpoint["id"] == "cp-1"


async def test_adelete_thread_native(
    async_saver_and_container: tuple[Any, MockContainerClient],
) -> None:
    saver, container = async_saver_and_container
    await saver.aput(
        _config(thread_id="t-del"),
        _checkpoint("cp-1", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
        _metadata(),
        {"m": "v1"},
    )
    assert any("t-del" in name for name in container.blobs)
    await saver.adelete_thread("t-del")
    assert not any("t-del" in name for name in container.blobs)
    assert await saver.aget_tuple(_config(thread_id="t-del")) is None


async def test_adelete_thread_fallback_warns_once(
    fallback_saver_and_container: tuple[Any, MockContainerClient],
    caplog: Any,
) -> None:
    saver, container = fallback_saver_and_container
    await saver.aput(
        _config(thread_id="t-del-fb"),
        _checkpoint("cp-1", channel_versions={"m": "v1"}, channel_values={"m": [1]}),
        _metadata(),
        {"m": "v1"},
    )
    assert any("t-del-fb" in name for name in container.blobs)
    with caplog.at_level("WARNING"):
        await saver.adelete_thread("t-del-fb")
    assert not any("t-del-fb" in name for name in container.blobs)
    warnings = [r for r in caplog.records if "aio_container_client" in r.getMessage()]
    assert len(warnings) == 1


def test_lock_scope_identity_is_account_and_container() -> None:
    container = MockContainerClient()
    setattr(container, "account_name", "acct")
    setattr(container, "container_name", "ckpts")
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    saver = getattr(module, "AzureBlobCheckpointSaver")(container_client=container)
    other = getattr(module, "AzureBlobCheckpointSaver")(container_client=container)
    assert saver.lock_scope_identity == "azure-blob:acct/ckpts" == other.lock_scope_identity


def test_lock_scope_identity_is_none_when_the_client_reports_no_names() -> None:
    module = importlib.import_module("azure_functions_langgraph.checkpointers.azure_blob")
    for account, name in [(None, "c"), ("a", None), ("", "c"), ("a", ""), (1, "c")]:
        container = MockContainerClient()
        setattr(container, "account_name", account)
        setattr(container, "container_name", name)
        saver = getattr(module, "AzureBlobCheckpointSaver")(container_client=container)
        assert saver.lock_scope_identity is None
