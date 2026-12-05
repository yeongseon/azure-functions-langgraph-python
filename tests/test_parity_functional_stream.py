from __future__ import annotations

from types import ModuleType

from pydantic import JsonValue
import pytest

from tests.test_parity_functional_task import functional as functional


@pytest.mark.parametrize(
    "true_streaming,async_mode", [(False, False), (False, True), (True, False), (True, True)]
)
def test_functional_stream_matches_direct_upstream(
    functional: ModuleType, true_streaming: bool, async_mode: bool
) -> None:
    if true_streaming:
        pytest.importorskip("azurefunctions.extensions.http.fastapi")
    call = functional.stream_transport(
        functional.workflow().my_workflow,
        native_json=True,
        true_streaming=true_streaming,
        async_mode=async_mode,
    )
    assert functional.stream_parity(call)["outcome"] == "pass"


@pytest.mark.parametrize("corruption", ["value", "terminal", "numeric-type"])
def test_functional_stream_corruption_fails_comparison(
    functional: ModuleType, corruption: str
) -> None:
    call = functional.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if corruption == "numeric-type":
            return status, body.replace("6", "6.0")
        return status, body.replace("6", "9") if corruption == "value" else body.replace(
            "event: end", "event: data"
        )

    result = functional.stream_parity(corrupt)
    assert result["outcome"] == "fail"
    assert result["comparisons"]["v1:scalar"] is False


def test_unrelated_v2_rejection_cannot_certify_envelope_validation(functional: ModuleType) -> None:
    # Given actual version admission mislabeled as envelope validation.
    call = functional.handler_transport()

    def corrupt(operation: str, payload: dict[str, JsonValue]) -> tuple[int, str]:
        status, body = call(operation, payload)
        if status == 422 and payload.get("version") == "v2":
            return 422, '{"detail":"Graph rejected output version"}'
        return status, body

    # When evidence is compared, then the missing-input rejection must remain distinguishable.
    result = functional.stream_parity(corrupt)
    assert result["outcome"] == "fail"
    assert result["comparisons"]["v2:missing"] is False
