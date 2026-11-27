"""The auth matrix: every secured operation x every way a token can be wrong.

The table of operations is static (pytest needs it at collection time), so one
extra test checks it against the served OpenAPI document: add an endpoint to the
API without adding it here, and that test fails.
"""

from typing import Any, NamedTuple

import pytest

from app.store import Tokens
from tests.support.client import ClientFactory
from tests.support.contracts import ProblemOut
from tests.support.openapi_contract import OpenApiContract

pytestmark = pytest.mark.contract


class Op(NamedTuple):
    operation_id: str
    method: str
    path: str
    scope: str
    success: int
    kwargs: dict[str, Any] | None = None  # extra arguments for requests, e.g. json=


OPERATIONS = [
    Op("listContacts", "GET", "/contacts", "contacts:read", 200),
    Op("createContact", "POST", "/contacts", "contacts:write", 201, {"json": {"name": "Mary", "email": "mary@example.com"}}),
    Op("getContact", "GET", "/contacts/c_1", "contacts:read", 200),
    Op("updateContact", "PATCH", "/contacts/c_1", "contacts:write", 200, {"json": {"name": "Ada King"}}),
    Op("deleteContact", "DELETE", "/contacts/c_1", "contacts:write", 204),
    Op("sendMessage", "POST", "/contacts/c_1/messages", "messages:write", 201,
       {"json": {"body": "Hi"}, "headers": {"Idempotency-Key": "auth-matrix"}}),
]  # fmt: skip

REALM = 'Bearer realm="contacts"'
INVALID = f'{REALM}, error="invalid_token"'

BAD_CREDENTIALS = [
    pytest.param(None, REALM, id="no Authorization header"),
    pytest.param("Basic YWxpY2U6c2VjcmV0", REALM, id="non-Bearer scheme"),
    pytest.param("Bearer ", REALM, id="Bearer without a token"),
    pytest.param("Bearer not-a-real-token", INVALID, id="unknown token"),
    pytest.param(f"Bearer {Tokens.ALICE_EXPIRED}", INVALID, id="expired token"),
]


def send(client: Any, op: Op, authorization: str | None) -> Any:
    kwargs = op.kwargs or {}
    headers = dict(kwargs.get("headers", {}))
    if authorization is not None:
        headers["Authorization"] = authorization
    return client.request(op.method, op.path, **{**kwargs, "headers": headers})


@pytest.mark.parametrize("op", OPERATIONS, ids=lambda op: op.operation_id)
@pytest.mark.parametrize(("authorization", "challenge"), BAD_CREDENTIALS)
def test_bad_credentials_get_401(
    client_as: ClientFactory, contract: OpenApiContract, op: Op, authorization: str | None, challenge: str
) -> None:
    response = send(client_as(None), op, authorization)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith(challenge)
    assert ProblemOut.model_validate(response.json()).type == "https://contacts.example/problems/unauthorized"
    contract.assert_conforms(response)


@pytest.mark.parametrize("op", OPERATIONS, ids=lambda op: op.operation_id)
def test_missing_scope_gets_403_naming_the_scope(client_as: ClientFactory, contract: OpenApiContract, op: Op) -> None:
    response = send(client_as(None), op, f"Bearer {Tokens.ALICE_NO_SCOPES}")

    assert response.status_code == 403
    assert response.headers["WWW-Authenticate"] == f'{REALM}, error="insufficient_scope", scope="{op.scope}"'
    contract.assert_conforms(response)


@pytest.mark.parametrize("op", OPERATIONS, ids=lambda op: op.operation_id)
def test_read_only_token_can_only_read(client_as: ClientFactory, op: Op) -> None:
    response = send(client_as(None), op, f"Bearer {Tokens.ALICE_READ_ONLY}")

    assert response.status_code == (op.success if op.scope == "contacts:read" else 403)


@pytest.mark.parametrize("op", OPERATIONS, ids=lambda op: op.operation_id)
def test_full_token_succeeds_and_scheme_is_case_insensitive(client_as: ClientFactory, op: Op) -> None:
    response = send(client_as(None), op, f"bearer {Tokens.ALICE}")

    assert response.status_code == op.success


def test_matrix_covers_every_secured_operation_in_the_spec(contract: OpenApiContract) -> None:
    published = {
        operation["operationId"]: operation["security"][0]["bearerAuth"]
        for item in contract.spec["paths"].values()
        for operation in item.values()
        if operation.get("security")  # /health is public: security: []
    }
    assert published == {op.operation_id: [op.scope] for op in OPERATIONS}
