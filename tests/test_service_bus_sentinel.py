"""Characterize ordinary Service Bus locking against main."""

from __future__ import annotations

import pytest

from azure_functions_langgraph import LangGraphApp
from azure_functions_langgraph.locks import InProcessThreadLock
from azure_functions_langgraph.triggers.service_bus import ThreadContentionError
from tests.test_service_bus import AsyncRecordingGraph, FakeServiceBusMessage, RecordingGraph


@pytest.mark.parametrize("async_mode", [False, True])
async def test_false_checkpointer_service_bus_retains_main_locking(async_mode: bool) -> None:
    # Given an ordinary delivery and a thread already owned by another run.
    graph = (
        AsyncRecordingGraph(checkpointer=False)
        if async_mode
        else RecordingGraph(checkpointer=False)
    )
    lock = InProcessThreadLock()
    app = LangGraphApp(thread_lock=lock)
    app.register_service_bus(
        graph,
        "jobs",
        connection="SB",
        queue_name="q",
        thread_id_factory=lambda msg: "thread",
        lock_timeout=0,
    )
    handler = next(
        f.get_user_function()
        for f in app.function_app.get_functions()
        if f.get_function_name() == "aflg_sb_jobs"
    )
    owner = lock.acquire("jobs", "thread")
    assert owner is not None

    # When the next delivery attempts the same thread, main rejects contention.
    try:
        with pytest.raises(ThreadContentionError):
            if async_mode:
                await handler(FakeServiceBusMessage(b"next"))
            else:
                handler(FakeServiceBusMessage(b"next"))
        # Then no user graph code runs concurrently with the owner.
        assert graph.calls == []
    finally:
        lock.release("jobs", "thread", owner)
