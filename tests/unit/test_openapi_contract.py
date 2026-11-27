"""Unit tests for OpenApiContract. A contract check that never fails is worse than none,
so each rule gets a response that should break it. No server or network needed."""

import json
from typing import Any

import pytest
import requests

from tests.support.openapi_contract import OpenApiContract

ITEM = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "name"],
    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
}
SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "t", "version": "1"},
    "paths": {
        "/items/{id}": {
            "get": {
                "responses": {
                    "200": {
                        "description": "ok",
                        "headers": {"X-Request-Id": {"required": True, "schema": {"type": "string"}}},
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}},
                    }
                }
            },
            "delete": {"responses": {"204": {"description": "gone"}}},
        },
        "/items/special": {"get": {"responses": {"200": {"description": "ok", "content": {"text/plain": {}}}}}},
        "/either": {
            "get": {
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {"oneOf": [{"$ref": "#/components/schemas/Item"}, {"type": "array"}]}
                            }
                        },
                    }
                }
            }
        },
    },
    "components": {"schemas": {"Item": ITEM}},
}
OK_HEADERS = {"Content-Type": "application/json", "X-Request-Id": "r1"}


def fake_response(
    method: str, path: str, status: int, body: Any = None, headers: dict[str, str] | None = None
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = b"" if body is None else json.dumps(body).encode()
    response.headers.update(headers or {})
    response.request = requests.Request(method, f"http://api.test{path}").prepare()
    return response


@pytest.fixture(scope="module")
def contract() -> OpenApiContract:
    return OpenApiContract(SPEC)


def test_a_valid_response_has_no_violations(contract: OpenApiContract) -> None:
    assert contract.violations(fake_response("GET", "/items/1", 200, {"id": 1, "name": "a"}, OK_HEADERS)) == []


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        pytest.param(fake_response("GET", "/nope", 200), "GET /nope is not in the spec", id="undocumented path"),
        pytest.param(fake_response("POST", "/items/1", 200), "POST /items/1 is not in the spec", id="undocumented method"),
        pytest.param(fake_response("GET", "/items/1", 418, {}, OK_HEADERS), "status 418 is not documented", id="undocumented status"),
        pytest.param(fake_response("GET", "/items/1", 200, {"id": 1, "name": "a"}, {"Content-Type": "text/html", "X-Request-Id": "r"}), 'content-type "text/html"', id="wrong content type"),
        pytest.param(fake_response("GET", "/items/1", 200, {"id": 1, "name": "a"}, {"Content-Type": "application/json"}), "required header X-Request-Id is missing", id="missing header"),
        pytest.param(fake_response("GET", "/items/1", 200, {"id": 1, "name": "a", "owner_id": 7}, OK_HEADERS), "Additional properties are not allowed ('owner_id'", id="undocumented field"),
        pytest.param(fake_response("GET", "/items/1", 200, {"id": "1", "name": "a"}, OK_HEADERS), "body/id: '1' is not of type 'integer'", id="wrong type"),
        pytest.param(fake_response("DELETE", "/items/1", 204, {"id": 1}), "expected no body for 204", id="body on a 204"),
        pytest.param(fake_response("GET", "/either", 200, {"id": 1, "name": 2}, OK_HEADERS), "body/name: 2 is not of type 'string'", id="oneOf names the field"),
    ],
)  # fmt: skip
def test_each_rule_catches_its_violation(contract: OpenApiContract, response: requests.Response, expected: str) -> None:
    assert expected in "\n".join(contract.violations(response))


def test_literal_paths_win_over_templates(contract: OpenApiContract) -> None:
    assert contract.find_template("/items/special") == "/items/special"
    assert contract.find_template("/items/42") == "/items/{id}"


def test_only_openapi_31_is_accepted() -> None:
    with pytest.raises(ValueError, match=r"3\.1"):
        OpenApiContract({**SPEC, "openapi": "3.0.3"})
