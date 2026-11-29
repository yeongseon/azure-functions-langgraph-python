"""Timer Trigger that resets stale run locks on AzureTableThreadStore.

Threads stuck in ``busy`` status (e.g. due to host crashes during graph
execution) are reclaimed so new runs can proceed.
"""

from __future__ import annotations

import logging
import os
from typing import Literal

import azure.functions as func
from azure.core.exceptions import AzureError
from azure_functions_langgraph.stores.azure_table import AzureTableThreadStore

app = func.FunctionApp()

logger = logging.getLogger(__name__)


def _build_thread_store() -> AzureTableThreadStore:
    """Build an AzureTableThreadStore from environment variables."""
    from azure.data.tables import TableClient

    conn_str = os.environ.get("AZURE_TABLE_CONNECTION_STRING", "").strip()
    table_name = os.environ.get("LANGGRAPH_TABLE_NAME", "langgraphthreads")

    if conn_str:
        return AzureTableThreadStore.from_table_client(
            table_client=TableClient.from_connection_string(
                conn_str, table_name, connection_timeout=3, read_timeout=3, retry_total=0
            ),
        )

    # Managed Identity path
    from azure.data.tables import TableClient
    from azure.identity import DefaultAzureCredential

    endpoint = os.environ.get("AZURE_TABLE_ENDPOINT", "")
    if not endpoint.strip():
        raise RuntimeError(
            "Set AZURE_TABLE_CONNECTION_STRING or AZURE_TABLE_ENDPOINT "
            "in local.settings.json (local) or Function App settings (Azure)."
        )
    credential = DefaultAzureCredential()
    table_client = TableClient(
        endpoint=endpoint,
        table_name=table_name,
        credential=credential,
        connection_timeout=3,
        read_timeout=3,
        retry_total=0,
    )
    return AzureTableThreadStore.from_table_client(table_client=table_client)


# Lazy singleton — built on first timer invocation
_thread_store: AzureTableThreadStore | None = None


@app.timer_trigger(
    schedule="0 */5 * * * *",  # every 5 minutes
    arg_name="timer",
    run_on_startup=False,
)
def reset_stale_locks(timer: func.TimerRequest) -> None:
    """Reset busy threads whose lock is older than the configured threshold."""
    global _thread_store  # noqa: PLW0603
    if _thread_store is None:
        _thread_store = _build_thread_store()

    try:
        older_than = int(os.environ.get("STALE_LOCK_THRESHOLD_SECONDS", "600"))
    except (ValueError, TypeError):
        logger.error("Invalid STALE_LOCK_THRESHOLD_SECONDS, falling back to 600")
        older_than = 600
    reset_status: Literal["idle", "error"] = "error"
    raw_status = os.environ.get("STALE_LOCK_RESET_STATUS", "error")
    if raw_status in ("idle", "error"):
        reset_status = "idle" if raw_status == "idle" else "error"
    else:
        logger.error("Invalid STALE_LOCK_RESET_STATUS=%r, falling back to 'error'", raw_status)

    try:
        count = _thread_store.reset_stale_locks(
            older_than_seconds=older_than,
            status=reset_status,
        )
    except AzureError:
        raise RuntimeError(
            "Azure Table Storage maintenance failed. Check the endpoint, firewall and permissions."
        ) from None

    if count:
        logger.warning("Reset %d stale thread lock(s)", count)
    else:
        logger.info("No stale locks found")

    if timer.past_due:
        logger.info("Timer is past due — execution was delayed")
