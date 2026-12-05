"""Service Bus agent — Azure Functions entry point.

Drives a LangGraph graph from an Azure Service Bus queue message. Each
delivery is mapped to a single ``invoke`` call. Graph exceptions are **not**
swallowed, so a failing run lets the Service Bus binding abandon/retry the
message according to your queue's delivery policy.

Set ``SERVICE_BUS_SESSIONS=true`` to bind a **session-enabled** queue instead: the
message ``session_id`` becomes the graph checkpoint ``thread_id``. See
``session_demo.py`` for an offline walkthrough that needs no Service Bus namespace.

Run from this directory:
    func start
"""

from __future__ import annotations

import os

from graph import compiled_graph

from azure_functions_langgraph import LangGraphApp

if (
    not os.environ.get("ServiceBusConnection", "").strip()
    and not os.environ.get("ServiceBusConnection__fullyQualifiedNamespace", "").strip()
):
    raise RuntimeError(
        "ServiceBusConnection is not set or is empty. Set it (or "
        "ServiceBusConnection__fullyQualifiedNamespace for identity-based access) "
        "in local.settings.json (local) or Function App settings (Azure)."
    )

sessions_enabled = os.environ.get("SERVICE_BUS_SESSIONS", "").strip().lower() in {
    "1",
    "true",
    "yes",
}

langgraph_app = LangGraphApp()

langgraph_app.register_service_bus(
    graph=compiled_graph,
    name="service_bus_agent",
    connection="ServiceBusConnection",
    queue_name=os.environ.get("SERVICE_BUS_QUEUE_NAME", "langgraph-jobs"),
    session=sessions_enabled,
)


app = langgraph_app.function_app
