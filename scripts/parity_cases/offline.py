"""Scoped tracing isolation for offline parity execution."""

from collections.abc import Iterator
from contextlib import contextmanager
import os
from threading import RLock
from typing import Final

from langchain_core.runnables.config import var_child_runnable_config
from langchain_core.tracers.context import tracing_v2_callback_var
from langsmith import tracing_context

_LOCK: Final = RLock()
_FLAGS: Final = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_HANDLER",
)


@contextmanager
def offline_execution() -> Iterator[None]:
    """Isolate inherited callbacks and serialize process-wide tracing overrides."""
    with _LOCK:
        previous = {flag: os.environ.get(flag) for flag in _FLAGS}
        callback_token = tracing_v2_callback_var.set(None)
        config_token = var_child_runnable_config.set(None)
        try:
            os.environ.update(dict.fromkeys(_FLAGS, "false"))
            with tracing_context(enabled=False):
                yield
        finally:
            var_child_runnable_config.reset(config_token)
            tracing_v2_callback_var.reset(callback_token)
            for flag, value in previous.items():
                if value is None:
                    os.environ.pop(flag, None)
                else:
                    os.environ[flag] = value
