from functools import wraps
import inspect

import pytest

from azure_functions_langgraph._execution_plan import (
    method_accepts_context,
    method_accepts_version,
    prepare_context,
    prepare_context_async,
)


def test_method_accepts_explicit_version_param() -> None:
    # Given a callable with an explicit keyword-only version parameter.
    def fn(input: str, *, version: str | None = None) -> None: ...

    # When probing its version capability.
    accepts_version = method_accepts_version(fn)

    # Then version can be forwarded.
    assert accepts_version is True


def test_method_accepts_var_keyword() -> None:
    # Given a callable accepting arbitrary keyword arguments.
    def fn(input: str, **kwargs: object) -> None: ...

    # When probing its version capability.
    accepts_version = method_accepts_version(fn)

    # Then version can be forwarded through the catch-all.
    assert accepts_version is True


def test_method_without_version_rejected() -> None:
    # Given a callable with no version parameter or keyword catch-all.
    def fn(input: str, config: str | None = None) -> None: ...

    # When probing its version capability.
    accepts_version = method_accepts_version(fn)

    # Then version must not be forwarded.
    assert accepts_version is False


def test_builtin_without_version_rejected() -> None:
    # Given a builtin without a version parameter or keyword catch-all.
    method = print

    # When probing its version capability.
    accepts_version = method_accepts_version(method)

    # Then version must not be forwarded, whether its signature is inspectable or not.
    assert accepts_version is False


@pytest.mark.parametrize("error_type", (TypeError, ValueError))
def test_uninspectable_method_rejected(error_type: type[Exception]) -> None:
    # Given a callable whose signature cannot be inspected.
    class Opaque:
        @property
        def __signature__(self) -> inspect.Signature:
            raise error_type("no signature")

        def __call__(self, input: str) -> None: ...

    method = Opaque()

    # When probing its version capability.
    accepts_version = method_accepts_version(method)

    # Then failed introspection must not advertise version support.
    assert accepts_version is False
    assert method_accepts_context(method) is False


async def test_context_preserves_explicit_none_and_accepts_sync_factory_on_async_route() -> None:
    def method(input: str, *, context: object) -> None: ...

    assert prepare_context(method, lambda auth: None, "authorized") == {"context": None}
    assert await prepare_context_async(method, lambda auth: None, "authorized") == {"context": None}


def test_context_rejects_positional_only_parameter() -> None:
    def method(context: object, /) -> None: ...

    assert method_accepts_context(method) is False


def test_context_does_not_trust_wrapped_signature_or_input_parameter_name() -> None:
    def upstream(input: str, *, context: object) -> None: ...

    @wraps(upstream)
    def wrapper(input: str, **kwargs: object) -> None: ...

    def context_named_input(context: object) -> None: ...

    assert method_accepts_context(wrapper) is False
    assert method_accepts_context(context_named_input) is False


async def test_context_cancellation_propagates() -> None:
    import asyncio

    def method(input: str, *, context: object) -> None: ...

    async def factory(auth: str) -> object:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await prepare_context_async(method, factory, "authorized")


def test_sync_rejection_requires_task_owner_to_drain_stopped_loop() -> None:
    import asyncio

    def method(input: str, *, context: object) -> None: ...

    async def pending() -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            raise RuntimeError("stopped-loop-context-canary")

    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(pending())
        loop.run_until_complete(asyncio.sleep(0))
        rejection = prepare_context(method, lambda auth: task, "authorized")
        assert rejection == (500, "Runtime context factory must be synchronous on this route")
        assert task.cancelling() == 1
        assert not task.done()
        loop.run_until_complete(asyncio.sleep(0))
        assert task.done()
    finally:
        loop.close()
