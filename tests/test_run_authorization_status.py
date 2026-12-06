from __future__ import annotations

import asyncio
import logging
from typing import Any

import anyio
import azure.functions as func
import pytest

from azure_functions_langgraph._run_authorization import (
    native_authorization_status,
    native_authorization_status_async,
)
from azure_functions_langgraph.authorization import (
    AuthorizationAction,
    AuthorizationContext,
    UnauthenticatedError,
    authorization_status,
    authorization_status_async,
)


@pytest.mark.parametrize("async_mode", [False, True])
@pytest.mark.parametrize("decision", ["allow", "deny", "unauthenticated", "error", "absent"])
async def test_native_policy_status_is_fail_closed(async_mode: bool, decision: str) -> None:
    # Given a policy result or an absent hook at the native boundary.
    context = AuthorizationContext(
        AuthorizationAction.RUN,
        "agent",
        None,
        func.HttpRequest(method="POST", url="https://example.test", body=b""),
    )

    def authorize(context: AuthorizationContext) -> bool:
        if decision == "unauthenticated":
            raise UnauthenticatedError
        if decision == "error":
            raise RuntimeError
        return decision == "allow"

    hook = None if decision == "absent" else authorize
    # When the boundary evaluates admission.
    status = (
        await native_authorization_status_async(hook, context)
        if async_mode
        else native_authorization_status(hook, context)
    )
    # Then only explicit allow or no-hook behavior admits execution.
    assert (
        status
        == {"allow": None, "deny": 403, "unauthenticated": 401, "error": 500, "absent": None}[
            decision
        ]
    )


_SECRET = "SECRET-CANARY-7f3a"


def _context() -> AuthorizationContext:
    return AuthorizationContext(
        AuthorizationAction.RUN,
        "agent",
        None,
        func.HttpRequest(method="POST", url="https://example.test", body=b""),
    )


@pytest.mark.parametrize("awaited", [False, True])
@pytest.mark.parametrize(
    ("value", "expected"), [(True, None), (1, 403), ("yes", 403), (None, 403), ({}, 403)]
)
async def test_classic_evaluators_allow_only_explicit_true(
    awaited: bool, value: object, expected: int | None
) -> None:
    # Given a callback returning a direct or awaited value.
    async def async_hook(context: AuthorizationContext) -> object:
        return value

    def hook(context: AuthorizationContext) -> object:
        return value

    chosen: Any = async_hook if awaited else hook
    # When both classic evaluators decide, then only an explicit True admits.
    assert await authorization_status_async(chosen, _context()) == expected
    assert await anyio.to_thread.run_sync(authorization_status, chosen, _context()) == expected


@pytest.mark.parametrize("awaited", [False, True])
async def test_classic_evaluators_contain_errors_without_leaking(
    awaited: bool, caplog: pytest.LogCaptureFixture
) -> None:
    # Given a callback whose exception carries a secret.
    async def async_hook(context: AuthorizationContext) -> bool:
        raise RuntimeError(_SECRET)

    def hook(context: AuthorizationContext) -> bool:
        raise RuntimeError(_SECRET)

    chosen: Any = async_hook if awaited else hook
    caplog.set_level(logging.DEBUG)
    # When evaluated, then status is 500 and one fixed record carries no detail.
    assert await authorization_status_async(chosen, _context()) == 500
    assert await anyio.to_thread.run_sync(authorization_status, chosen, _context()) == 500
    records = [r for r in caplog.records if r.name == "azure_functions_langgraph.authorization"]
    assert [r.getMessage() for r in records] == ["Authorization callback failed"] * 2
    assert all(r.exc_info is None and r.exc_text is None for r in records)
    assert _SECRET not in caplog.text


async def test_classic_async_evaluator_does_not_swallow_cancellation() -> None:
    def hook(context: AuthorizationContext) -> bool:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await authorization_status_async(hook, _context())
