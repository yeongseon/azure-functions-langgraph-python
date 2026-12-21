from threading import Event, Thread
from unittest.mock import patch

import azure.functions as func
import pytest

from azure_functions_langgraph.locks import InProcessThreadLock
from azure_functions_langgraph.platform import _store_renewal
from azure_functions_langgraph.platform._common import PlatformRouteDeps
from azure_functions_langgraph.platform.stores import InMemoryThreadStore


def test_stop_waits_for_inflight_renewal_failure() -> None:
    # Given a real renewal worker blocked inside store I/O when cleanup starts.
    store = InMemoryThreadStore()
    deps = PlatformRouteDeps(
        registrations={},
        thread_store=store,
        thread_lock=InProcessThreadLock(),
        auth_level=func.AuthLevel.FUNCTION,
        max_stream_response_bytes=1024,
    )
    entered = Event()
    failure = OSError("private-renewal-canary")

    def renew(thread_id: str, owner_token: str) -> bool:
        entered.set()
        renewal = _store_renewal._STORE_RENEWALS[owner_token]
        assert renewal.stop.wait(2)
        raise failure

    with (
        patch.object(_store_renewal, "RENEWAL_INTERVAL", 0),
        patch.object(store, "renew_run_lock", side_effect=renew),
    ):
        _store_renewal._start_store_renewal(deps, "thread", "owner")
        assert entered.wait(2)
        renewal = _store_renewal._STORE_RENEWALS["owner"]
        # When cleanup stops and joins the in-flight renewal.
        result = _store_renewal.stop_store_renewal("owner")

    # Then its late failure is observed and neither thread nor registry entry remains.
    assert result is failure
    assert renewal.worker is not None
    assert not renewal.worker.is_alive()
    assert "owner" not in _store_renewal._STORE_RENEWALS


def test_failed_worker_start_leaves_no_registry_entry() -> None:
    # Given the worker cannot be started after the store lock has been acquired.
    deps = PlatformRouteDeps(
        registrations={},
        thread_store=InMemoryThreadStore(),
        thread_lock=InProcessThreadLock(),
        auth_level=func.AuthLevel.FUNCTION,
        max_stream_response_bytes=1024,
    )
    with patch.object(Thread, "start", side_effect=RuntimeError("cannot start thread")):
        # When / Then startup fails normally and cleanup has no unstarted worker to join.
        with pytest.raises(RuntimeError, match="cannot start thread"):
            _store_renewal._start_store_renewal(deps, "thread", "owner")
    assert _store_renewal.stop_store_renewal("owner") is None


def test_stop_is_bounded_when_renewal_call_never_returns() -> None:
    # Given a renewal worker blocked inside store I/O that ignores the stop event.
    store = InMemoryThreadStore()
    deps = PlatformRouteDeps(
        registrations={},
        thread_store=store,
        thread_lock=InProcessThreadLock(),
        auth_level=func.AuthLevel.FUNCTION,
        max_stream_response_bytes=1024,
    )
    entered = Event()
    unblock = Event()

    def renew(thread_id: str, owner_token: str) -> bool:
        entered.set()
        unblock.wait(10)
        return True

    results: list[Exception | None] = []
    with (
        patch.object(_store_renewal, "RENEWAL_INTERVAL", 0),
        patch.object(_store_renewal, "RENEWAL_STOP_TIMEOUT", 0.05),
        patch.object(store, "renew_run_lock", side_effect=renew),
    ):
        _store_renewal._start_store_renewal(deps, "thread", "owner")
        assert entered.wait(2)
        renewal = _store_renewal._STORE_RENEWALS["owner"]
        # When cleanup stops renewal from the request thread.
        stopper = Thread(target=lambda: results.append(_store_renewal.stop_store_renewal("owner")))
        stopper.start()
        stopper.join(2)
        stalled = stopper.is_alive()
        unblock.set()
        stopper.join(2)
        assert renewal.worker is not None
        renewal.worker.join(2)

    # Then cleanup returns promptly with a terminal timeout error, drops the registry
    # entry, and the abandoned worker exits once its call returns.
    assert not stalled
    assert isinstance(results[0], _store_renewal.RunLockRenewalStopTimeoutError)
    assert "owner" not in _store_renewal._STORE_RENEWALS
    assert not renewal.worker.is_alive()


def _deps() -> PlatformRouteDeps:
    return PlatformRouteDeps(
        registrations={},
        thread_store=InMemoryThreadStore(),
        thread_lock=InProcessThreadLock(),
        auth_level=func.AuthLevel.FUNCTION,
        max_stream_response_bytes=1024,
    )


def test_concurrent_registration_and_stop_leave_registry_empty() -> None:
    deps = _deps()
    errors: list[BaseException] = []

    def cycle(index: int) -> None:
        try:
            _store_renewal._start_store_renewal(deps, f"thread-{index}", f"owner-{index}")
            assert _store_renewal.stop_store_renewal(f"owner-{index}") is None
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=cycle, args=(index,)) for index in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert not errors
    assert not _store_renewal._STORE_RENEWALS


def test_stop_racing_worker_start_joins_started_worker() -> None:
    deps = _deps()
    start_entered = Event()
    start_proceed = Event()
    real_start = Thread.start
    blocked = False

    def blocking_start(self: Thread) -> None:
        nonlocal blocked
        if self.daemon and not blocked:
            blocked = True
            start_entered.set()
            assert start_proceed.wait(5)
        real_start(self)

    errors: list[BaseException] = []
    results: list[Exception | None] = []

    def starter() -> None:
        try:
            _store_renewal._start_store_renewal(deps, "thread", "owner")
        except BaseException as exc:
            errors.append(exc)

    def stopper() -> None:
        try:
            results.append(_store_renewal.stop_store_renewal("owner"))
        except BaseException as exc:
            errors.append(exc)

    with patch.object(Thread, "start", blocking_start):
        start_thread = Thread(target=starter)
        start_thread.start()
        assert start_entered.wait(2)
        stop_thread = Thread(target=stopper)
        stop_thread.start()
        # Give the stopper a chance to race the unstarted worker.
        stop_thread.join(0.2)
        start_proceed.set()
        start_thread.join(5)
        stop_thread.join(5)

    assert not errors
    assert results == [None]
    assert not _store_renewal._STORE_RENEWALS


def test_concurrent_stop_hands_off_failure_exactly_once() -> None:
    store = InMemoryThreadStore()
    deps = PlatformRouteDeps(
        registrations={},
        thread_store=store,
        thread_lock=InProcessThreadLock(),
        auth_level=func.AuthLevel.FUNCTION,
        max_stream_response_bytes=1024,
    )
    entered = Event()
    failure = OSError("renewal failed")

    def renew(thread_id: str, owner_token: str) -> bool:
        entered.set()
        renewal = _store_renewal._STORE_RENEWALS[owner_token]
        assert renewal.stop.wait(2)
        raise failure

    results: list[Exception | None] = []
    with (
        patch.object(_store_renewal, "RENEWAL_INTERVAL", 0),
        patch.object(store, "renew_run_lock", side_effect=renew),
    ):
        _store_renewal._start_store_renewal(deps, "thread", "owner")
        assert entered.wait(2)
        stoppers = [
            Thread(target=lambda: results.append(_store_renewal.stop_store_renewal("owner")))
            for _ in range(2)
        ]
        for thread in stoppers:
            thread.start()
        for thread in stoppers:
            thread.join(5)

    assert sorted(result is failure for result in results) == [False, True]
    assert results.count(None) == 1
    assert not _store_renewal._STORE_RENEWALS
