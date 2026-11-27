"""The error matrix: each row is one way a request can go wrong, and exactly what
the client must get back (status, problem type, and which field is blamed)."""

from typing import Any

import pytest

from app.store import Tokens
from tests.conftest import LiveServer
from tests.support.client import ClientFactory, ContactsClient
from tests.support.contracts import ProblemOut
from tests.support.openapi_contract import OpenApiContract

pytestmark = pytest.mark.contract

ALICE = {"Authorization": f"Bearer {Tokens.ALICE}"}
JSON = {"Content-Type": "application/json"}

CASES = [
    # id, method, path, request kwargs, status, problem slug, blamed field
    ("malformed JSON", "POST", "/contacts", {"data": '{"name":', "headers": JSON}, 400, "bad-request", None),
    ("missing Idempotency-Key", "POST", "/contacts/c_1/messages", {"json": {"body": "Hi"}}, 400, "bad-request", ("parameter", "Idempotency-Key")),
    ("another user's contact", "GET", "/contacts/c_4", {}, 404, "not-found", None),
    ("unknown route", "GET", "/does-not-exist", {}, 404, "not-found", None),
    ("duplicate email, any case", "POST", "/contacts", {"json": {"name": "Ada", "email": "ADA@example.com"}}, 409, "conflict", None),
    ("missing required field", "POST", "/contacts", {"json": {"name": "No Email"}}, 422, "validation-error", ("pointer", "/email")),
    ("undocumented field", "POST", "/contacts", {"json": {"name": "A", "email": "a@example.com", "nickname": "x"}}, 422, "validation-error", ("pointer", "/nickname")),
    ("phone not in E.164", "POST", "/contacts", {"json": {"name": "A", "email": "a@example.com", "phone": "555-1234"}}, 422, "validation-error", ("pointer", "/phone")),
    ("explicit null in a patch", "PATCH", "/contacts/c_1", {"json": {"name": None}}, 422, "validation-error", ("pointer", "/name")),
    ("empty patch", "PATCH", "/contacts/c_1", {"json": {}}, 422, "validation-error", ("pointer", "")),
    ("limit out of range", "GET", "/contacts", {"params": {"limit": 0}}, 422, "validation-error", ("parameter", "limit")),
    ("limit not a number", "GET", "/contacts", {"params": {"limit": "ten"}}, 422, "validation-error", ("parameter", "limit")),
    ("tampered cursor", "GET", "/contacts", {"params": {"cursor": "garbage"}}, 422, "validation-error", ("parameter", "cursor")),
    ("message too long", "POST", "/contacts/c_1/messages", {"json": {"body": "x" * 1001}, "headers": {"Idempotency-Key": "k"}}, 422, "validation-error", ("pointer", "/body")),
]  # fmt: skip


@pytest.mark.parametrize(
    ("method", "path", "kwargs", "status", "slug", "blamed"),
    [pytest.param(*case[1:], id=case[0]) for case in CASES],
)
def test_error_responses(
    api: ContactsClient,
    contract: OpenApiContract,
    method: str,
    path: str,
    kwargs: dict[str, Any],
    status: int,
    slug: str,
    blamed: tuple[str, str] | None,
) -> None:
    response = api.request(method, path, **kwargs)

    assert response.status_code == status
    assert response.headers["Content-Type"] == "application/problem+json"
    problem = ProblemOut.model_validate(response.json())
    assert problem.type == f"https://contacts.example/problems/{slug}"
    assert problem.status == status  # RFC 9457: must match the HTTP status
    assert problem.instance == path
    if blamed:
        kind, name = blamed
        assert name in [getattr(e, kind) for e in problem.errors or []]
    if contract.find_template(path):  # an unknown route has no operation to check against
        contract.assert_conforms(response)


def test_authentication_is_checked_before_validation(client_as: ClientFactory) -> None:
    """An anonymous caller must not learn the request schema from validation errors."""
    response = client_as(None).request("POST", "/contacts", json={"name": 42})

    assert response.status_code == 401


def test_idempotency_key_reused_with_a_different_body(api: ContactsClient, contract: OpenApiContract) -> None:
    api.send_message("c_1", "First", idempotency_key="key-3")
    response = api.send_message("c_1", "Second", idempotency_key="key-3")

    assert response.status_code == 422
    assert response.json()["type"] == "https://contacts.example/problems/idempotency-key-reused"
    contract.assert_conforms(response)


def test_500_does_not_leak_internals(
    api: ContactsClient, contract: OpenApiContract, live_server: LiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise ConnectionError("connection refused: 10.0.0.12:5432")

    # The server runs in this process, so we can break its store directly.
    monkeypatch.setattr(live_server.store, "list_contacts", broken)

    response = api.list_contacts()

    assert response.status_code == 500
    contract.assert_conforms(response)
    assert response.json() == {
        "type": "https://contacts.example/problems/internal-error",
        "title": "Internal server error",
        "status": 500,
        "detail": "An unexpected error occurred.",
        "instance": "/contacts",
    }
    assert "10.0.0.12" not in response.text


def test_405_lists_the_allowed_methods(api: ContactsClient) -> None:
    """RFC 9110 requires Allow on a 405. Schemathesis caught that it was missing."""
    response = api.request("PUT", "/contacts")

    assert response.status_code == 405
    assert response.headers["Allow"] == "GET, POST"
    assert ProblemOut.model_validate(response.json()).type == "https://contacts.example/problems/method-not-allowed"
