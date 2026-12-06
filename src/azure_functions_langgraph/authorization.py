from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from enum import StrEnum
import inspect
import logging
from typing import Protocol

import azure.functions as func

logger = logging.getLogger(__name__)


class AuthorizationAction(StrEnum):
    THREAD_CREATE = "thread:create"
    THREAD_READ = "thread:read"
    THREAD_UPDATE = "thread:update"
    THREAD_DELETE = "thread:delete"
    THREAD_SEARCH = "thread:search"
    RUN = "run"
    STATE_READ = "state:read"
    STATE_UPDATE = "state:update"
    HISTORY_READ = "history:read"


@dataclass(frozen=True, slots=True)
class AuthorizationContext:
    action: AuthorizationAction
    graph_name: str | None
    thread_id: str | None
    request: func.HttpRequest


class UnauthenticatedError(Exception):
    """Signal that authorization failed because no principal was authenticated."""


class ThreadAuthorizer(Protocol):
    def __call__(self, context: AuthorizationContext) -> bool | Awaitable[bool]: ...


def authorization_status(
    authorize: ThreadAuthorizer | None,
    context: AuthorizationContext,
) -> int | None:
    if authorize is None:
        return None
    try:
        result = authorize(context)
        if inspect.isawaitable(result):
            awaitable = result

            async def await_result() -> object:
                return await awaitable

            allowed = asyncio.run(await_result())
        else:
            allowed = result
    except UnauthenticatedError:
        return 401
    except Exception:  # Policy boundary: fail closed without logging callback exception text.
        logger.error("Authorization callback failed")
        return 500
    return None if allowed is True else 403


async def authorization_status_async(
    authorize: ThreadAuthorizer | None,
    context: AuthorizationContext,
) -> int | None:
    """Evaluate sync or async policies without starting a nested event loop."""
    if authorize is None:
        return None
    try:
        result = authorize(context)
        allowed = await result if inspect.isawaitable(result) else result
    except UnauthenticatedError:
        return 401
    except Exception:  # Policy boundary: fail closed without logging callback exception text.
        logger.error("Authorization callback failed")
        return 500
    return None if allowed is True else 403
