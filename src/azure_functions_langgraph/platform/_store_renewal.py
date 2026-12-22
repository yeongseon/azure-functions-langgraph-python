from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Final

from azure_functions_langgraph.platform._common import PlatformRouteDeps, logger

RENEWAL_INTERVAL: Final = 20
# Upper bound (seconds) a request cleanup waits for a renewal worker that is
# blocked inside a store call. The worker is a daemon and exits on its own once
# that call returns; it is never force-stopped.
RENEWAL_STOP_TIMEOUT: Final = 5.0


@dataclass(slots=True)
class StoreRenewal:
    """Mutable handoff of a renewal worker's terminal failure to run cleanup."""

    stop: threading.Event = field(default_factory=threading.Event)
    worker: threading.Thread | None = None
    failure: Exception | None = None


class RunLockRenewalError(RuntimeError):
    """The store no longer guarantees ownership of the active run."""


class RunLockReleaseRejectedError(RunLockRenewalError):
    """The store ignored this run's release because the run no longer owned the thread."""


class RunLockRenewalStopTimeoutError(RunLockRenewalError):
    """The renewal worker was still inside a store call when cleanup stopped waiting."""


_STORE_RENEWALS: dict[str, StoreRenewal] = {}
# Guards the registry lifecycle (register/start/pop) and every
# StoreRenewal.failure handoff. It is never held across a worker join or a
# store call, so a blocked renewal cannot stall registration or cleanup.
_STORE_RENEWALS_LOCK = threading.Lock()


def _start_store_renewal(deps: PlatformRouteDeps, thread_id: str, owner_token: str) -> None:
    renew = getattr(deps.thread_store, "renew_run_lock", None)
    if not callable(renew):
        return
    renewal = StoreRenewal()

    def worker() -> None:
        try:
            while not renewal.stop.wait(RENEWAL_INTERVAL):
                if not renew(thread_id, owner_token):
                    with _STORE_RENEWALS_LOCK:
                        renewal.failure = RunLockRenewalError()
                    logger.error("Run-lock renewal lost ownership for thread %s", thread_id)
                    return
        except Exception as exc:
            # Worker boundary: preserve arbitrary store failures for request cleanup.
            with _STORE_RENEWALS_LOCK:
                renewal.failure = exc
            logger.error(
                "Run-lock renewal failed for thread %s (%s)", thread_id, type(exc).__name__
            )

    renewal.worker = threading.Thread(target=worker, daemon=True)
    # Register and start atomically so a concurrent stop can never pop and
    # join a worker that has not started yet.
    with _STORE_RENEWALS_LOCK:
        _STORE_RENEWALS[owner_token] = renewal
        try:
            renewal.worker.start()
        except RuntimeError:
            _STORE_RENEWALS.pop(owner_token, None)
            raise


def stop_store_renewal(owner_token: str) -> Exception | None:
    with _STORE_RENEWALS_LOCK:
        renewal = _STORE_RENEWALS.pop(owner_token, None)
    if renewal is None:
        return None
    renewal.stop.set()
    worker = renewal.worker
    if worker is not None:
        # Join outside the registry lock: the worker may need the lock to
        # hand off its failure while cleanup waits for it.
        worker.join(RENEWAL_STOP_TIMEOUT)
        with _STORE_RENEWALS_LOCK:
            failure = renewal.failure
        if worker.is_alive() and failure is None:
            # The in-flight renew cannot be cancelled. Report a terminal state so
            # cleanup records an error; the later store release stays fenced by the
            # owner token and ETag, so a late renew cannot mutate a newer owner.
            logger.error(
                "Run-lock renewal worker still blocked after %.1fs; abandoning it",
                RENEWAL_STOP_TIMEOUT,
            )
            return RunLockRenewalStopTimeoutError()
    with _STORE_RENEWALS_LOCK:
        return renewal.failure
