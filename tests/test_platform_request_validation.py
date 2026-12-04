"""Characterize the shared model-validation stage through registered routes."""

import json
from pathlib import Path
import warnings

import azure.functions as func
import pytest

from tests.test_platform_routes import _build_platform_app, _get_fn


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize(
    ("route", "invalid", "location", "error_type"),
    [
        ("create", {"metadata": "private-canary"}, "metadata", "dict_type"),
        ("update", {"metadata": "private-canary"}, "metadata", "dict_type"),
        ("search", {"status": "private-canary"}, "status", "literal_error"),
        ("count", {"status": "private-canary"}, "status", "literal_error"),
        ("state_update", {}, "values", "missing"),
        ("history", {"limit": 0}, "limit", "greater_than_equal"),
    ],
)
def test_unknown_fields_precede_model_validation(
    route: str,
    invalid: dict[str, str | int],
    location: str,
    error_type: str,
    strict: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given an unknown thread, an unknown field, and an invalid known field.
    monkeypatch.setenv("AZFUNC_LANGGRAPH_PLATFORM_STRICT", "1" if strict else "0")
    app = _build_platform_app()
    handler = _get_fn(app.function_app, f"aflg_platform_threads_{route}")
    request = func.HttpRequest(
        method="PATCH" if route == "update" else "POST",
        url="/threads",
        body=json.dumps({**invalid, "future_field": True}).encode(),
        route_params={"thread_id": "missing"},
    )

    # When validation sees competing failures before any resource lookup.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        response = handler(request)

    # Then strict unknown-field rejection wins, otherwise sanitized validation wins.
    assert response.status_code == (400 if strict else 422)
    assert response.mimetype == "application/json"
    if strict:
        assert json.loads(response.get_body()) == {
            "detail": "Unknown request field(s) rejected in strict mode: future_field. "
            "Unset AZFUNC_LANGGRAPH_PLATFORM_STRICT to ignore unknown fields instead."
        }
        assert caught == []
    else:
        assert json.loads(response.get_body()) == {
            "detail": [{"loc": [location], "type": error_type}]
        }
        assert len(caught) == 1
        assert caught[0].category is UserWarning
        assert Path(caught[0].filename).name == "_threads.py"
    assert b"private-canary" not in response.get_body()


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("route", ["search", "count"])
def test_unsupported_filter_precedes_unknown_fields_and_validation(
    route: str, strict: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given unsupported, unknown, and invalid fields in the same request.
    monkeypatch.setenv("AZFUNC_LANGGRAPH_PLATFORM_STRICT", "1" if strict else "0")
    app = _build_platform_app()
    handler = _get_fn(app.function_app, f"aflg_platform_threads_{route}")
    request = func.HttpRequest(
        method="POST",
        url="/threads",
        body=b'{"sort_by":"created_at","future_field":true,"status":"invalid"}',
    )

    # When the actual route processes the conflicting failures.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        response = handler(request)

    # Then the unsupported filter wins without reaching unknown-field warnings.
    assert response.status_code == 501
    assert json.loads(response.get_body()) == {"detail": "Unsupported filter(s): sort_by"}
    assert caught == []


@pytest.mark.parametrize("body", [b"null", b"[]"])
@pytest.mark.parametrize(
    "route", ["create", "update", "search", "count", "state_update", "history"]
)
def test_non_object_body_retains_route_specific_error(route: str, body: bytes) -> None:
    # Given non-object JSON and a missing resource on path-based routes.
    app = _build_platform_app()
    handler = _get_fn(app.function_app, f"aflg_platform_threads_{route}")
    request = func.HttpRequest(
        method="PATCH" if route == "update" else "POST",
        url="/threads",
        body=body,
        route_params={"thread_id": "missing"},
    )

    # When the registered route reads and validates the body.
    response = handler(request)

    # Then only create/PATCH defer non-object rejection to model validation.
    model_validation = route in {"create", "update"}
    assert response.status_code == (422 if model_validation else 400)
    assert json.loads(response.get_body()) == {
        "detail": [{"loc": [], "type": "model_type"}]
        if model_validation
        else "Request body must be a JSON object"
    }
