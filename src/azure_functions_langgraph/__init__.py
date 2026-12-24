"""Azure Functions LangGraph — Deploy LangGraph agents as Azure Functions."""

from __future__ import annotations

import importlib
from importlib.machinery import PathFinder
import importlib.util
from typing import TYPE_CHECKING

__version__ = "0.17.2"

if TYPE_CHECKING:
    from azure_functions_langgraph.app import LangGraphApp, get_langgraph_metadata
    from azure_functions_langgraph.contracts import (
        AppMetadata,
        ErrorResponse,
        GraphInfo,
        HealthResponse,
        InvokeRequest,
        InvokeResponse,
        RegisteredGraphMetadata,
        RouteMetadata,
        StateResponse,
        StreamRequest,
    )
    from azure_functions_langgraph.observability import (
        LoggingRunObserver,
        NoOpRunObserver,
        RunContext,
        RunObserver,
        RunRejectedReason,
        RunTransport,
    )
    from azure_functions_langgraph.protocols import (
        AsyncInvocableGraph,
        AsyncStreamableGraph,
        CloneableGraph,
        InvocableGraph,
        LangGraphLike,
        StatefulGraph,
        StreamableGraph,
    )
    from azure_functions_langgraph.streaming import StreamingLangGraphApp
    from azure_functions_langgraph.triggers.service_bus import (
        ServiceBusMessageLike,
        ThreadContentionError,
        default_message_mapper,
    )


# Maps a public attribute name to the (module_path, attribute) it lazily imports.
# Keeps ``import azure_functions_langgraph`` cheap: heavy deps (azure-functions,
# langgraph) are only imported when the corresponding symbol is first accessed.
_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "LangGraphApp": ("azure_functions_langgraph.app", "LangGraphApp"),
    "get_langgraph_metadata": ("azure_functions_langgraph.app", "get_langgraph_metadata"),
    # Contracts
    "InvokeRequest": ("azure_functions_langgraph.contracts", "InvokeRequest"),
    "InvokeResponse": ("azure_functions_langgraph.contracts", "InvokeResponse"),
    "StreamRequest": ("azure_functions_langgraph.contracts", "StreamRequest"),
    "HealthResponse": ("azure_functions_langgraph.contracts", "HealthResponse"),
    "GraphInfo": ("azure_functions_langgraph.contracts", "GraphInfo"),
    "ErrorResponse": ("azure_functions_langgraph.contracts", "ErrorResponse"),
    "StateResponse": ("azure_functions_langgraph.contracts", "StateResponse"),
    # Metadata dataclasses
    "AppMetadata": ("azure_functions_langgraph.contracts", "AppMetadata"),
    "RegisteredGraphMetadata": ("azure_functions_langgraph.contracts", "RegisteredGraphMetadata"),
    "RouteMetadata": ("azure_functions_langgraph.contracts", "RouteMetadata"),
    # Protocols
    "InvocableGraph": ("azure_functions_langgraph.protocols", "InvocableGraph"),
    "AsyncInvocableGraph": ("azure_functions_langgraph.protocols", "AsyncInvocableGraph"),
    "StreamableGraph": ("azure_functions_langgraph.protocols", "StreamableGraph"),
    "AsyncStreamableGraph": ("azure_functions_langgraph.protocols", "AsyncStreamableGraph"),
    "LangGraphLike": ("azure_functions_langgraph.protocols", "LangGraphLike"),
    "StatefulGraph": ("azure_functions_langgraph.protocols", "StatefulGraph"),
    "CloneableGraph": ("azure_functions_langgraph.protocols", "CloneableGraph"),
    # Observability
    "RunObserver": ("azure_functions_langgraph.observability", "RunObserver"),
    "RunContext": ("azure_functions_langgraph.observability", "RunContext"),
    "NoOpRunObserver": ("azure_functions_langgraph.observability", "NoOpRunObserver"),
    "RunRejectedReason": ("azure_functions_langgraph.observability", "RunRejectedReason"),
    "RunTransport": ("azure_functions_langgraph.observability", "RunTransport"),
    "LoggingRunObserver": ("azure_functions_langgraph.observability", "LoggingRunObserver"),
    "OTelRunObserver": ("azure_functions_langgraph.observability_otel", "OTelRunObserver"),
    # Triggers (issue #409)
    "default_message_mapper": (
        "azure_functions_langgraph.triggers.service_bus",
        "default_message_mapper",
    ),
    "ServiceBusMessageLike": (
        "azure_functions_langgraph.triggers.service_bus",
        "ServiceBusMessageLike",
    ),
    "ThreadContentionError": (
        "azure_functions_langgraph.triggers.service_bus",
        "ThreadContentionError",
    ),
    # Streaming transport (issue #406)
    "StreamingLangGraphApp": (
        "azure_functions_langgraph.streaming",
        "StreamingLangGraphApp",
    ),
}

# Symbols whose import failure means the optional runtime deps are missing;
# surface a friendly install hint instead of the raw ImportError.
_REQUIRES_RUNTIME_DEPS = frozenset({"LangGraphApp"})

# Symbols whose import failure means an optional extra is missing; surface an
# install hint naming the extra instead of the raw ImportError.
_REQUIRES_EXTRA: dict[str, str] = {
    "OTelRunObserver": "otel",
    "StreamingLangGraphApp": "streaming",
}


def __getattr__(name: str) -> object:
    try:
        module_path, attr = _LAZY_IMPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        if name in _REQUIRES_RUNTIME_DEPS:
            raise ImportError(
                "LangGraphApp requires 'azure-functions' and 'langgraph'. "
                "Install them with: pip install azure-functions-langgraph"
            ) from exc
        extra = _REQUIRES_EXTRA.get(name)
        if extra is not None:
            raise ImportError(
                f"{name} requires the optional {extra!r} extra. "
                f"Install it with: pip install azure-functions-langgraph[{extra}]"
            ) from exc
        raise
    return getattr(module, attr)


__all__ = [
    "LangGraphApp",
    "__version__",
    # Contracts
    "InvokeRequest",
    "InvokeResponse",
    "StreamRequest",
    "HealthResponse",
    "GraphInfo",
    "ErrorResponse",
    "StateResponse",
    # Toolkit metadata
    "get_langgraph_metadata",
    "AppMetadata",
    "RegisteredGraphMetadata",
    "RouteMetadata",
    # Protocols
    "InvocableGraph",
    "AsyncInvocableGraph",
    "StreamableGraph",
    "AsyncStreamableGraph",
    "LangGraphLike",
    "StatefulGraph",
    "CloneableGraph",
    # Observability
    "RunObserver",
    "RunContext",
    "NoOpRunObserver",
    "RunRejectedReason",
    "RunTransport",
    "LoggingRunObserver",
    "OTelRunObserver",
    # Triggers
    "default_message_mapper",
    "ServiceBusMessageLike",
    "ThreadContentionError",
    # Streaming
    "StreamingLangGraphApp",
]


def _otel_installed() -> bool:
    # Look the API up without importing anything: ``import azure_functions_langgraph``
    # must not load an optional dependency.
    parent = importlib.util.find_spec("opentelemetry")
    if parent is None:
        return False
    locations = parent.submodule_search_locations
    return PathFinder.find_spec("opentelemetry.trace", locations) is not None


# A star import resolves every name in ``__all__``, so an optional symbol whose
# extra is missing would make the whole import fail. Explicit imports of it still
# raise the install hint from ``__getattr__``.
if not _otel_installed():
    __all__.remove("OTelRunObserver")
