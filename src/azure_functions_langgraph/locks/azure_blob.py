"""Azure Blob lease-backed distributed ThreadLock.

Uses the Azure Blob Storage lease API to coordinate a per-thread lock across
multiple Azure Functions instances. Each ``(graph_name, thread_id)`` maps to
a marker blob; acquiring the lock means holding an exclusive lease on that
blob. Releasing the lock releases the lease.

Lease semantics recap (see the Azure Blob REST reference for details):

* A blob can have at most one active lease at any time.
* Leases can be finite (15-60 seconds) or infinite (``-1``).
* Attempting to acquire a held lease returns ``409 LeaseAlreadyPresent``.
* This class renews leases in the background by default: a per-instance
  daemon thread renews every active lease at ``lease_duration / 3``
  intervals until :meth:`close` (or process exit). Pass
  ``auto_renew=False`` to opt out — a finite lease then behaves as it
  did before renewal support: it silently expires mid-execution and
  lets another instance acquire the same ``(graph_name, thread_id)``
  lock, and construction emits a :class:`UserWarning` to make the
  trade-off visible.
* Infinite leases (``lease_duration=-1``) never need renewal but must
  be broken manually if a host crashes.

Renewal resilience:

* A single *transient* renewal failure (network blip, timeout,
  throttling, 5xx) does **not** drop the lease from local tracking. The
  Azure lease is still valid for roughly two more renewal intervals, so
  the daemon retries on the next tick. Only after
  :data:`_MAX_CONSECUTIVE_RENEWAL_FAILURES` consecutive transient
  failures is the lease treated as lost.
* A *definitive* lease-loss error (the lease id no longer matches, the
  lease is gone, or a ``412`` precondition failure) marks the local
  entry ``lost`` immediately — but the entry is **kept** locally
  occupied until :meth:`release` runs, so the same process cannot
  reacquire the key while its original graph execution may still be
  running.

.. warning::
    This lock is best-effort under mid-run lease loss. If a lease is
    genuinely lost while a graph execution is still running, this lock
    alone cannot prevent another Function App instance from acquiring
    the same ``(graph_name, thread_id)`` and writing concurrently —
    preventing that would require cancelling the in-flight execution or
    fencing the checkpoint writes, neither of which this lock does.

Opt-in write guard (``guard_checkpoint_writes=True``):

* The lock can hand each acquisition an
  :class:`~azure_functions_langgraph.locks.guard.OwnershipGuard` bound to that
  acquisition's **original** owner token. A guard-aware checkpoint saver
  (:class:`~azure_functions_langgraph.checkpointers.azure_blob.AzureBlobCheckpointSaver`)
  checks it before every upload and rejects the write with
  :class:`~azure_functions_langgraph.locks.guard.ThreadLeaseLostError` once the
  lock has *detected* loss.
* "Detected" is exactly what this class already tracks locally: a definitive
  renewal failure or exhausted renewals (``lost``), a released token, a closed
  lock, or the same key re-acquired under a newer token. It deliberately does
  **not** infer expiry from the clock, so a frozen host, a starved renewal
  thread, ``auto_renew=False`` or an infinite lease can leave loss undetected.
* This is not fencing. A check can pass an instant before an upload that is
  then accepted, and nothing stops the stale graph or its side effects outside
  the checkpoint store.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
import importlib
import logging
import secrets
import threading
import time
from typing import Any, Protocol, cast
from urllib.parse import quote
import warnings

from azure_functions_langgraph.locks.guard import (
    LeaseLossReason,
    OwnershipGuard,
    ThreadLeaseLostError,
)

logger = logging.getLogger(__name__)


class _BlobLeaseClientProtocol(Protocol):
    def release(self) -> None: ...
    def renew(self) -> None: ...


class _BlobClientProtocol(Protocol):
    def acquire_lease(
        self, lease_duration: int, lease_id: str | None = ...
    ) -> _BlobLeaseClientProtocol: ...

    def upload_blob(self, data: bytes, overwrite: bool = ...) -> Any: ...


class _ContainerClientProtocol(Protocol):
    def get_blob_client(self, blob: str) -> _BlobClientProtocol: ...


# Lease duration constants (Azure Blob lease API limits).
_LEASE_DURATION_MIN = 15
_LEASE_DURATION_MAX = 60
_LEASE_DURATION_INFINITE = -1

# Polling backoff for blocking acquire when a lease is already held elsewhere.
_POLL_INTERVAL_MIN = 0.05
_POLL_INTERVAL_MAX = 0.5

# Renewal cadence: renew each active lease this fraction of lease_duration
# before expiry. 1/3 means the Azure lease stays valid for roughly two more
# renewal ticks after a single failed renewal call, so a transient failure can
# be retried on the next tick instead of abandoning the lease immediately.
_LEASE_RENEWAL_FRACTION = 3
# How many *consecutive* transient renewal failures may occur before the lease
# is marked ``lost``. With the 1/3 cadence above, the Azure lease has typically
# already expired by the time this many consecutive renewals have failed, so
# continuing to retry buys nothing. Note the key stays locally occupied even
# once marked ``lost`` — it is only removed from tracking by ``release()`` — so a
# lost lease never silently frees the slot for a concurrent in-process caller.
_MAX_CONSECUTIVE_RENEWAL_FAILURES = 3
# Deadline for join() when close() stops the renewal thread. Bounded so a
# stuck Azure call cannot indefinitely block interpreter shutdown.
_RENEWAL_SHUTDOWN_TIMEOUT = 5.0

# Upper bound on renewal worker threads. Each renewal tick renews all active
# leases concurrently through this pool so one slow/hung ``renew()`` call cannot
# delay renewals for the other keys; the pool is bounded so a burst of tracked
# leases (or several simultaneously hung calls) cannot spawn unbounded threads.
_RENEWAL_MAX_WORKERS = 16

# Azure error codes that mean the lease is *definitively* gone (as opposed to a
# transient network/service failure that should be retried on the next tick).
_DEFINITIVE_LEASE_LOSS_ERROR_CODES = frozenset(
    code.lower()
    for code in (
        "LeaseLost",
        "LeaseIdMismatchWithLeaseOperation",
        "LeaseNotPresentWithLeaseOperation",
        "LeaseIdMissing",
    )
)


@dataclass
class _LeaseState:
    """Mutable per-key tracking record for one held Azure Blob lease.

    Attributes:
        lease: The Azure ``BlobLeaseClient`` (or protocol-compatible stub).
        token: Opaque owner token returned by :meth:`acquire` and required by
            :meth:`release`, so a stale caller cannot free a lease that has
            since been re-acquired under the same key by a newer execution.
        consecutive_failures: Count of consecutive *transient* renewal
            failures since the last successful renewal. Reset to ``0`` on
            every successful renewal.
        last_successful_renewal: ``time.monotonic()`` timestamp of the last
            successful ``renew()`` (or of acquisition, before the first
            renewal).
        lost: ``True`` once the lease is known to be gone (definitive loss or
            too many consecutive transient failures). A lost entry is kept
            locally occupied so the same process does not reacquire the key
            until :meth:`release` clears it.
        last_error: The most recent renewal exception, for diagnostics.
    """

    lease: _BlobLeaseClientProtocol
    token: str = field(default_factory=lambda: secrets.token_hex(16))
    consecutive_failures: int = 0
    last_successful_renewal: float = field(default_factory=time.monotonic)
    lost: bool = False
    last_error: BaseException | None = None


class _LeaseOwnershipGuard:
    """Ownership guard bound to one acquisition's original owner token.

    Created by :meth:`AzureBlobLeaseThreadLock.ownership_guard`. It never
    performs I/O and never takes the lock's internal mutex (see
    :meth:`AzureBlobLeaseThreadLock._ownership_problem`), so it is safe to call
    from checkpoint writes on any thread, including an event-loop thread.

    ``repr`` / ``str`` are a constant: the guard travels inside run configs
    that may be serialized by user code or stream payloads, and must never
    expose the owner token. Copies share the guard itself: it holds a lock
    reference and is not meaningfully copyable.
    """

    __slots__ = ("_graph_name", "_lock", "_reported", "_thread_id", "_token")

    def __init__(
        self,
        lock: AzureBlobLeaseThreadLock,
        graph_name: str,
        thread_id: str,
        token: str,
    ) -> None:
        self._lock = lock
        self._graph_name = graph_name
        self._thread_id = thread_id
        self._token = token
        self._reported = False

    def check(self) -> None:
        reason = self._lock._ownership_problem((self._graph_name, self._thread_id), self._token)
        if reason is None:
            return
        # Normally one WARNING per guard (one per run), later rejections at DEBUG,
        # so a run that attempts many writes after loss does not flood the log
        # (concurrent first rejections may both warn). Never log the owner token.
        log = logger.debug if self._reported else logger.warning
        self._reported = True
        log(
            "Ownership guard rejected an operation for %s/%s: thread lock ownership is no "
            "longer held (%s). This is locally detected loss, not proof that a stale write "
            "occurred.",
            self._graph_name,
            self._thread_id,
            reason,
        )
        raise ThreadLeaseLostError(
            reason=reason, graph_name=self._graph_name, thread_id=self._thread_id
        )

    def __repr__(self) -> str:
        return "<OwnershipGuard>"

    def __copy__(self) -> _LeaseOwnershipGuard:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> _LeaseOwnershipGuard:
        return self


class AzureBlobLeaseThreadLock:
    """Distributed per-thread lock backed by Azure Blob leases.

    Coordinates ``(graph_name, thread_id)`` locking across multiple Azure
    Functions instances by holding an exclusive lease on a marker blob per
    thread. Any :class:`~azure.storage.blob.ContainerClient` will do — the
    same container as the ``AzureBlobCheckpointSaver`` is a natural fit but
    a dedicated container is fine too.

    .. warning::
        By default this class renews Azure Blob leases in the background
        (a per-instance daemon thread renews every active lease at
        ``lease_duration / 3`` intervals). Pass ``auto_renew=False`` to
        opt out — construction then emits a :class:`UserWarning` because
        a finite ``lease_duration`` can silently expire mid-execution and
        let another instance acquire the same ``(graph_name, thread_id)``
        lock, allowing concurrent writes to single-writer checkpointers.
        Call :meth:`close` for graceful shutdown of the renewal thread
        when the lock instance is no longer needed; Azure Functions
        workers do not typically need this because the daemon thread
        dies when the interpreter exits.

    Example:
        >>> from azure.storage.blob import ContainerClient
        >>> from azure_functions_langgraph import LangGraphApp
        >>> from azure_functions_langgraph.locks import AzureBlobLeaseThreadLock
        >>>
        >>> container = ContainerClient.from_connection_string(conn, "thread-locks")
        >>> if not container.exists():
        ...     container.create_container()
        >>> lock = AzureBlobLeaseThreadLock(container_client=container)
        >>> app = LangGraphApp(thread_lock=lock)

    Args:
        container_client: An ``azure.storage.blob.ContainerClient`` bound to
            the container where marker blobs will live. The container must
            already exist — this class never creates it (that decision
            belongs to app-level infrastructure code).
        lease_duration: Lease length in seconds. Must be 15-60 (finite) or
            ``-1`` (infinite). Defaults to 60. With ``auto_renew=True``
            (the default), a background daemon thread renews every active
            lease at ``lease_duration / 3`` intervals, so execution time
            is no longer bounded by the lease. Set ``auto_renew=False``
            to disable renewal — a finite lease then silently expires
            mid-execution and lets another instance acquire the same
            lock. Finite leases also auto-expire on the service if
            :meth:`release` never runs (host crash, scale-in), giving you
            a crash-recovery mechanism. Infinite leases require an
            operator to break them manually when a host crashes.
        blob_prefix: Prefix applied to every marker blob so lock blobs are
            visually grouped inside the container. Defaults to
            ``"thread-locks/"``.
        auto_renew: If ``True`` (default), start a per-instance daemon
            thread that renews every active lease at
            ``lease_duration / 3`` intervals until :meth:`close` (or
            process exit). If ``False``, no renewal happens and
            construction emits a :class:`UserWarning` when
            ``lease_duration`` is finite, since finite leases will
            silently expire mid-execution. Ignored for
            ``lease_duration=-1`` (infinite leases are not renewable).
        guard_checkpoint_writes: If ``True``, :meth:`ownership_guard` returns
            a guard bound to each acquisition's original owner token, so a
            guard-aware checkpoint saver rejects writes after this lock has
            **detected** loss of ownership (see the module docstring for the
            exact contract). Defaults to ``False``, which leaves behavior
            unchanged. This is not fencing. Loss is only detected through
            automatic renewal, so enabling it with ``auto_renew=False`` or an
            infinite lease emits a :class:`UserWarning`: such a lock still
            rejects writes after release, close or re-acquisition, but it
            cannot notice a lease that lapses on the service.

    Thread-safety:
        Safe for concurrent ``acquire`` / ``release`` calls from multiple
        threads. Only one thread in this process can hold a given lease at
        a time (the Azure API enforces this globally); this class enforces
        it locally by returning ``False`` from :meth:`acquire` when a lease
        is already tracked for the key.
    """

    def __init__(
        self,
        *,
        container_client: _ContainerClientProtocol,
        lease_duration: int = _LEASE_DURATION_MAX,
        blob_prefix: str = "thread-locks/",
        auto_renew: bool = True,
        guard_checkpoint_writes: bool = False,
    ) -> None:
        if lease_duration != _LEASE_DURATION_INFINITE and not (
            _LEASE_DURATION_MIN <= lease_duration <= _LEASE_DURATION_MAX
        ):
            raise ValueError(
                f"lease_duration must be -1 (infinite) or between "
                f"{_LEASE_DURATION_MIN} and {_LEASE_DURATION_MAX} seconds; got {lease_duration}"
            )

        try:
            azure_blob_module = importlib.import_module("azure.storage.blob")
        except ImportError as exc:
            raise ImportError(
                "AzureBlobLeaseThreadLock requires optional dependency "
                "'azure-storage-blob'. Install with: "
                "pip install azure-functions-langgraph[azure-blob]"
            ) from exc

        azure_container_client = getattr(azure_blob_module, "ContainerClient", None)
        if azure_container_client is None or not isinstance(
            container_client, azure_container_client
        ):
            raise TypeError(
                "container_client must be an instance of azure.storage.blob.ContainerClient"
            )

        try:
            azure_core_exceptions = importlib.import_module("azure.core.exceptions")
        except (
            ImportError
        ) as exc:  # pragma: no cover - defensive; installed with azure-storage-blob
            raise ImportError(
                "AzureBlobLeaseThreadLock requires 'azure-core'. "
                "Install with: pip install azure-functions-langgraph[azure-blob]"
            ) from exc
        resource_exists_error = getattr(azure_core_exceptions, "ResourceExistsError", None)
        http_response_error = getattr(azure_core_exceptions, "HttpResponseError", None)
        if resource_exists_error is None or http_response_error is None:
            raise ImportError(  # pragma: no cover - defensive
                "azure.core.exceptions is missing ResourceExistsError or HttpResponseError; "
                "azure-core installation may be corrupt."
            )

        self._container_client: _ContainerClientProtocol = cast(
            _ContainerClientProtocol, container_client
        )
        self._lease_duration = lease_duration
        self._prefix = blob_prefix
        self._resource_exists_error: type[BaseException] = cast(
            type[BaseException], resource_exists_error
        )
        self._http_response_error: type[BaseException] = cast(
            type[BaseException], http_response_error
        )
        self._active_leases: dict[tuple[str, str], _LeaseState] = {}
        self._active_leases_guard = threading.Lock()
        self._guard_checkpoint_writes = guard_checkpoint_writes

        self._auto_renew: bool = auto_renew and lease_duration != _LEASE_DURATION_INFINITE
        self._closed: bool = False
        self._shutdown_event: threading.Event = threading.Event()
        self._renewal_thread: threading.Thread | None = None
        self._renewal_interval: float = 0.0
        # Per-call client-side timeout for a single ``renew()`` and the pool used
        # to run renewals concurrently. Both stay unset when auto-renewal is off.
        self._renewal_call_timeout: float = 0.0
        self._renewal_executor: ThreadPoolExecutor | None = None

        if lease_duration != _LEASE_DURATION_INFINITE and not auto_renew:
            warnings.warn(
                f"AzureBlobLeaseThreadLock(lease_duration={lease_duration}, "
                "auto_renew=False) is finite and auto-renewal is disabled. "
                "If a graph execution exceeds lease_duration seconds, the "
                "lease will silently expire mid-execution and another "
                "instance may acquire the same (graph_name, thread_id) "
                "lock, allowing concurrent writes to single-writer "
                "checkpointers. Enable auto_renew=True (the default) or "
                "pass lease_duration=-1 (infinite) whenever graph "
                "execution can exceed 60 seconds.",
                UserWarning,
                stacklevel=2,
            )

        if guard_checkpoint_writes and not self._auto_renew:
            warnings.warn(
                "AzureBlobLeaseThreadLock(guard_checkpoint_writes=True) without "
                "automatic renewal (auto_renew=False or lease_duration=-1) cannot "
                "detect a lease that lapses on the service: the guard still rejects "
                "checkpoint writes after the token is released, the lock is closed "
                "or the key is re-acquired in this process, but it will not notice "
                "loss of the lease itself. Keep auto_renew=True with a finite "
                "lease_duration for loss detection.",
                UserWarning,
                stacklevel=2,
            )

        if self._auto_renew:
            self._renewal_interval = lease_duration / _LEASE_RENEWAL_FRACTION
            # Bound each renew() by one renewal interval: a call still pending
            # when the next tick is due is abandoned (counted as a transient
            # failure) so a hung call never stalls the loop or later ticks.
            self._renewal_call_timeout = self._renewal_interval
            self._renewal_executor = ThreadPoolExecutor(
                max_workers=_RENEWAL_MAX_WORKERS,
                thread_name_prefix=f"azblob-lease-renew-{id(self):x}",
            )
            self._renewal_thread = threading.Thread(
                target=self._renewal_worker,
                name=f"azblob-lease-renew-{id(self):x}",
                daemon=True,
            )
            self._renewal_thread.start()

    def _blob_name(self, graph_name: str, thread_id: str) -> str:
        """Return the URL-safe blob path for ``(graph_name, thread_id)``."""
        # ``safe=""`` percent-encodes every reserved char, so graph names or
        # thread IDs containing ``/``, ``?``, ``#`` etc. cannot escape the
        # marker prefix and clash with unrelated lock blobs.
        return f"{self._prefix}{quote(graph_name, safe='')}/{quote(thread_id, safe='')}"

    def _ensure_marker(self, blob_client: _BlobClientProtocol) -> None:
        """Idempotently create the marker blob so it can be leased."""
        try:
            blob_client.upload_blob(b"", overwrite=False)
        except self._resource_exists_error:
            # Expected on every acquire after the first — the marker blob is
            # created once and reused for every subsequent lease attempt.
            return
        except self._http_response_error as exc:
            # The marker already exists AND is currently leased by another
            # host. A conditional (``overwrite=False``) upload against a leased
            # blob is rejected by Azure with a lease-conflict error (e.g. 412
            # ``LeaseIdMissing`` / 409) rather than ``ResourceExistsError``.
            # A leased blob provably already exists, so this is equivalent to
            # the existing-marker case: swallow it and let the caller proceed
            # to ``acquire_lease`` (which will report contention as ``None``).
            # Any non-lease HTTP error (auth/RBAC/network) still propagates.
            if self._is_lease_conflict(exc):
                return
            raise

    def acquire(self, graph_name: str, thread_id: str, timeout: float = 0.0) -> str | None:
        """Attempt to hold an Azure Blob lease for ``(graph_name, thread_id)``.

        Semantics match :meth:`ThreadLock.acquire`:

        * ``timeout=0.0`` — non-blocking. Returns immediately.
        * ``timeout>0.0`` — polls the Azure API with jittered backoff until
          the lease is acquired or the deadline expires.

        A key that is already tracked locally — **including** one whose lease
        has been marked ``lost`` but not yet released — is never acquired
        without hitting Azure, so the original execution retains exclusive
        local ownership until it releases. With ``timeout=0.0`` that returns
        ``None`` immediately; with a positive ``timeout`` the call waits for
        the local holder to release, exactly as it waits for a remote one.
        """
        key = (graph_name, thread_id)
        deadline = time.monotonic() + timeout if timeout > 0.0 else 0.0
        # Local check: do not hammer Azure if we already track a lease (a
        # lost-but-unreleased entry still counts as occupied). A positive
        # timeout waits for that local holder just as it waits for a remote one.
        while True:
            with self._active_leases_guard:
                if self._closed:
                    raise RuntimeError(
                        "AzureBlobLeaseThreadLock is closed and cannot acquire new leases"
                    )
                vacant = key not in self._active_leases
            remaining = deadline - time.monotonic()
            if timeout <= 0.0:
                if vacant:
                    break
                return None
            # A waiting attempt whose deadline has passed is rejected even if
            # the holder just released (same as the in-process lock).
            if remaining <= 0.0:
                return None
            if vacant:
                break
            time.sleep(min(remaining, _POLL_INTERVAL_MAX, max(_POLL_INTERVAL_MIN, remaining / 2)))

        blob_client = self._container_client.get_blob_client(self._blob_name(graph_name, thread_id))
        self._ensure_marker(blob_client)

        while True:
            with self._active_leases_guard:
                if self._closed:
                    raise RuntimeError(
                        "AzureBlobLeaseThreadLock is closed and cannot acquire new leases"
                    )
            try:
                lease = blob_client.acquire_lease(lease_duration=self._lease_duration)
            except self._http_response_error as exc:
                if not self._is_lease_conflict(exc):
                    raise
                if timeout <= 0.0 or time.monotonic() >= deadline:
                    return None
                remaining = deadline - time.monotonic()
                time.sleep(min(_POLL_INTERVAL_MAX, max(_POLL_INTERVAL_MIN, remaining / 2)))
                continue

            with self._active_leases_guard:
                # Concurrent local acquire may have won the race — release the
                # lease we just took and report failure so callers stay
                # consistent with the fast-path check above.
                if key in self._active_leases:
                    try:
                        lease.release()
                    except Exception:  # pragma: no cover - defensive
                        logger.debug(
                            "Failed to release race-loser lease for %s/%s",
                            graph_name,
                            thread_id,
                            exc_info=True,
                        )
                    return None
                if self._closed:
                    # close() ran while the Azure acquire_lease() call above
                    # was in flight. It saw nothing locally registered and
                    # already stopped the renewal executor, so this lease
                    # would otherwise be returned from an already-closed
                    # lock with no live renewal worker (#642). Release it
                    # here instead of registering it.
                    try:
                        lease.release()
                    except Exception:  # pragma: no cover - defensive
                        logger.debug(
                            "Failed to release post-close race lease for %s/%s",
                            graph_name,
                            thread_id,
                            exc_info=True,
                        )
                    raise RuntimeError(
                        "AzureBlobLeaseThreadLock is closed and cannot acquire new leases"
                    )
                state = _LeaseState(lease=lease)
                self._active_leases[key] = state
            return state.token

    def release(self, graph_name: str, thread_id: str, token: str) -> None:
        """Release the Azure Blob lease for ``(graph_name, thread_id)``.

        Best-effort — never raises. If ``token`` does not match the owner
        token of the currently-tracked lease (e.g. the key was dropped and
        re-acquired by a newer execution), release is a no-op logged at DEBUG
        so the newer owner is preserved. If the tracked lease was already
        marked ``lost`` (definitive loss or exhausted renewals), the local
        entry is simply cleared without calling ``lease.release()`` because
        the lease is gone. Otherwise the lease is released best-effort;
        failures during release are logged at DEBUG and left for lease expiry
        (or manual break) to recover.
        """
        key = (graph_name, thread_id)
        with self._active_leases_guard:
            state = self._active_leases.get(key)
            if state is None:
                logger.debug(
                    "release() called for unknown lease key %s/%s; ignoring",
                    graph_name,
                    thread_id,
                )
                return
            if state.token != token:
                logger.debug(
                    "release() owner mismatch for %s/%s; lease is held by a "
                    "newer owner, ignoring stale release",
                    graph_name,
                    thread_id,
                )
                return
            self._active_leases.pop(key, None)
        if state.lost:
            # Lease already gone — nothing to release on the service side.
            logger.debug(
                "release() clearing lost lease entry for %s/%s (no service release)",
                graph_name,
                thread_id,
            )
            return
        try:
            state.lease.release()
        except Exception:
            logger.debug(
                "Failed to release blob lease for %s/%s; will expire naturally",
                graph_name,
                thread_id,
                exc_info=True,
            )

    def ownership_guard(self, graph_name: str, thread_id: str, token: str) -> OwnershipGuard | None:
        """Return a guard bound to ``token``, or ``None`` when guarding is off.

        Implements :class:`~azure_functions_langgraph.locks.guard.OwnershipGuardProvider`.
        With ``guard_checkpoint_writes=False`` (the default) this returns
        ``None`` and nothing about the lock's behavior changes. Otherwise the
        returned guard rejects a checkpoint write with
        :class:`~azure_functions_langgraph.locks.guard.ThreadLeaseLostError`
        once this lock has *detected* that ``token`` no longer owns
        ``(graph_name, thread_id)``: the lease is marked lost, the token was
        released, the lock was closed, or the key now belongs to a newer token.

        The guard is bound to the **original** ``token``. It never means "the
        current owner of this thread", so a stale execution cannot inherit a
        newer owner's identity. This is not fencing: see the module docstring.
        """
        if not self._guard_checkpoint_writes:
            return None
        return _LeaseOwnershipGuard(self, graph_name, thread_id, token)

    def _ownership_problem(self, key: tuple[str, str], token: str) -> LeaseLossReason | None:
        """Return why ``token`` no longer owns ``key``, or ``None`` if it still does.

        Deliberately **lock-free**: it must not take ``_active_leases_guard``.
        ``acquire`` holds that mutex while it releases a race-loser or
        post-close lease (a service call), so a checkpoint write checking
        ownership on an event-loop thread could otherwise block behind
        somebody else's network round trip. A plain ``dict.get`` and attribute
        reads are atomic under the GIL, and a guard check is advisory (it can
        always be stale by one instant), so no consistent snapshot is needed.

        ``_closed`` is read first because :meth:`close` sets it before it joins
        the renewal thread and clears the entries.
        """
        if self._closed:
            return "released"
        state = self._active_leases.get(key)
        if state is None:
            return "released"
        if state.token != token:
            return "superseded"
        if state.lost:
            return "lost"
        return None

    def _renew_all_once(self) -> None:
        """Renew every currently tracked lease exactly once.

        Safe to call from any thread. When auto-renewal is enabled the renewals
        run **concurrently** on a bounded pool and each ``renew()`` call is
        bounded by :attr:`_renewal_call_timeout`, so one slow or hung call
        neither delays the other keys' renewals nor stalls later ticks. A call
        still pending when its timeout elapses is treated as a transient
        failure (the key is retried, then marked ``lost`` after
        :data:`_MAX_CONSECUTIVE_RENEWAL_FAILURES` consecutive misses). When
        auto-renewal is disabled (no pool) the renewals run sequentially.

        Renewal failures are classified:

        * **Definitive lease-loss** (see :meth:`_is_definitive_lease_loss`):
          the entry is marked ``lost`` but kept locally occupied so the same
          process cannot reacquire the key until :meth:`release` runs.
        * **Transient failure** (anything else, including a timed-out call):
          the entry is kept and its ``consecutive_failures`` counter is
          incremented so the next tick retries. Only after
          :data:`_MAX_CONSECUTIVE_RENEWAL_FAILURES` consecutive transient
          failures is the entry marked ``lost``.

        A successful renewal resets ``consecutive_failures`` to ``0``.
        """
        with self._active_leases_guard:
            snapshot = [
                (key, state) for key, state in self._active_leases.items() if not state.lost
            ]
        if not snapshot:
            return

        executor = self._renewal_executor
        if executor is None:
            # No pool (auto_renew disabled) — renew sequentially in-thread.
            for key, state in snapshot:
                try:
                    state.lease.renew()
                except Exception as exc:
                    self._handle_renew_failure(key, state, exc)
                else:
                    self._record_renew_success(key, state)
            return

        futures: dict[Future[None], tuple[tuple[str, str], _LeaseState]] = {}
        for key, state in snapshot:
            future = executor.submit(state.lease.renew)
            futures[future] = (key, state)
        done, not_done = wait(futures, timeout=self._renewal_call_timeout)
        for future in done:
            key, state = futures[future]
            renew_exc = future.exception()
            if renew_exc is not None:
                self._handle_renew_failure(key, state, renew_exc)
            else:
                self._record_renew_success(key, state)
        for future in not_done:
            # Call exceeded the client-side timeout; abandon it and count the
            # miss as a transient failure. The orphaned thread stays parked in
            # the bounded pool until its renew() returns, and the key is marked
            # lost after enough consecutive misses, so the leak is bounded.
            key, state = futures[future]
            self._handle_renew_failure(
                key,
                state,
                TimeoutError("lease renew() exceeded the client-side renewal timeout"),
            )

    def _record_renew_success(self, key: tuple[str, str], state: _LeaseState) -> None:
        """Reset failure tracking for a lease that just renewed successfully."""
        with self._active_leases_guard:
            if self._active_leases.get(key) is state:
                state.consecutive_failures = 0
                state.last_successful_renewal = time.monotonic()
                state.last_error = None

    def _handle_renew_failure(
        self, key: tuple[str, str], state: _LeaseState, exc: BaseException
    ) -> None:
        """Apply the transient-vs-definitive policy for one failed renewal."""
        definitive = self._is_definitive_lease_loss(exc)
        with self._active_leases_guard:
            # A concurrent release() may have swapped/removed the entry; only
            # act if this is still the same state object.
            if self._active_leases.get(key) is not state:
                return
            state.last_error = exc
            if definitive:
                state.lost = True
                logger.warning(
                    "Azure Blob lease for %s/%s is lost (definitive lease-loss "
                    "on renew); keeping the key locally occupied until release. "
                    "Another instance may now acquire this lock.",
                    key[0],
                    key[1],
                    exc_info=True,
                )
                return
            state.consecutive_failures += 1
            if state.consecutive_failures >= _MAX_CONSECUTIVE_RENEWAL_FAILURES:
                state.lost = True
                logger.warning(
                    "Azure Blob lease for %s/%s failed renewal %d consecutive "
                    "times; treating as lost and keeping the key locally "
                    "occupied until release. Another instance may now acquire "
                    "this lock.",
                    key[0],
                    key[1],
                    state.consecutive_failures,
                    exc_info=True,
                )
            else:
                logger.warning(
                    "Transient failure renewing Azure Blob lease for %s/%s "
                    "(%d/%d consecutive); will retry on the next renewal tick.",
                    key[0],
                    key[1],
                    state.consecutive_failures,
                    _MAX_CONSECUTIVE_RENEWAL_FAILURES,
                    exc_info=True,
                )

    def _renewal_worker(self) -> None:
        """Daemon loop: call :meth:`_renew_all_once` every renewal interval."""
        while not self._shutdown_event.wait(timeout=self._renewal_interval):
            self._renew_all_once()

    def close(self) -> None:
        """Stop the renewal thread and release every active lease.

        Idempotent and safe to call from any thread. After :meth:`close`,
        any :meth:`acquire` call raises :class:`RuntimeError` — the lock is
        terminal and cannot take new leases. :meth:`release` remains safe
        (it is a no-op for keys that are no longer tracked). Entries already
        marked ``lost`` are dropped without a service-side release (their
        lease is gone).
        """
        if self._closed:
            return
        self._closed = True
        self._shutdown_event.set()
        thread = self._renewal_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=_RENEWAL_SHUTDOWN_TIMEOUT)
        executor = self._renewal_executor
        if executor is not None:
            # Don't wait on in-flight renewals — a hung renew() must not block
            # shutdown; cancel_futures drops any that never started running.
            executor.shutdown(wait=False, cancel_futures=True)
        with self._active_leases_guard:
            remaining = list(self._active_leases.items())
            self._active_leases.clear()
        for key, state in remaining:
            if state.lost:
                continue
            try:
                state.lease.release()
            except Exception:
                logger.debug(
                    "Failed to release blob lease for %s/%s during close",
                    key[0],
                    key[1],
                    exc_info=True,
                )

    def __del__(self) -> None:  # pragma: no cover - GC timing not deterministic
        try:
            self.close()
        except Exception:  # nosec B110 - GC cleanup; nothing actionable if close() fails during interpreter shutdown
            pass

    def _is_lease_conflict(self, exc: BaseException) -> bool:
        """Return True if *exc* is a lease-already-present conflict."""
        # Azure returns 409 for lease conflicts, with error_code=LeaseAlreadyPresent
        # or LeaseIdMissing. Prefer error_code when populated; fall back to status.
        error_code = getattr(exc, "error_code", None)
        if isinstance(error_code, str) and error_code.lower().startswith("lease"):
            return True
        status_code = getattr(exc, "status_code", None)
        return status_code == 409

    def _is_definitive_lease_loss(self, exc: BaseException) -> bool:
        """Return True if *exc* means the lease is *definitively* gone.

        Distinguishes a genuine lease-loss (the lease id no longer matches,
        the lease is not present, or a ``412`` precondition failure) from a
        transient service/network error that should be retried on the next
        renewal tick. Prefers the Azure ``error_code`` allowlist; falls back
        to a ``412 Precondition Failed`` status, which the Blob lease API
        returns when the lease id is no longer valid.
        """
        error_code = getattr(exc, "error_code", None)
        if isinstance(error_code, str) and error_code.lower() in _DEFINITIVE_LEASE_LOSS_ERROR_CODES:
            return True
        # 412 Precondition Failed on a renew means the lease id is no longer
        # valid (lease broken/changed). 409/5xx/timeouts are treated as
        # transient and retried.
        status_code = getattr(exc, "status_code", None)
        return status_code == 412
