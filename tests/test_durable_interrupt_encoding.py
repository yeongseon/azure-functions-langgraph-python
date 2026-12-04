from __future__ import annotations

from langgraph.types import Interrupt

from azure_functions_langgraph.durable._activity import execute_langgraph_run_impl
from azure_functions_langgraph.durable._state import DurableRunPayload
from azure_functions_langgraph.locks import InProcessThreadLock
from tests.test_durable_execution_parity import Reg
from tests.test_service_bus import RecordingGraph


async def test_durable_interrupt_result_retains_main_string_encoding() -> None:
    interrupted = Interrupt(value={"answer": False}, id="stable-id")
    graph = RecordingGraph(result={"__interrupt__": [interrupted]})

    result = await execute_langgraph_run_impl(
        DurableRunPayload("run", "echo", {}),
        registry={"echo": Reg(graph)},
        thread_lock=InProcessThreadLock(),
    )

    assert result.activity_status == "success"
    assert result.result == {"__interrupt__": [str(interrupted)]}
