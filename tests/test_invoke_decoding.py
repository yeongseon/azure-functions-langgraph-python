import pytest

from azure_functions_langgraph._execution_plan import decode_invoke_input
from azure_functions_langgraph.contracts import InvokeRequest


def test_decode_preserves_empty_input() -> None:
    # Given an admitted empty dictionary.
    request = InvokeRequest(input={})
    # When it is decoded for execution.
    result = decode_invoke_input(request)
    # Then it remains a dictionary, not null continuation.
    assert result == {}


def test_decode_rejects_bypassed_input_validation() -> None:
    # Given an internal caller that bypassed the request validators.
    request = InvokeRequest.model_construct(input=None, command=None)
    # When it is decoded, then the invariant fails even with assertions disabled.
    with pytest.raises(RuntimeError, match="missing input"):
        decode_invoke_input(request)
