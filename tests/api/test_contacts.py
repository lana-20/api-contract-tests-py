"""Happy paths for every operation, over real HTTP.

Each response is checked two ways:
  - against the OpenAPI document the server publishes (jsonschema), and
  - against the consumer's own Pydantic models (tests/support/contracts.py).
"""

from typing import Any

import pytest

from tests.support.client import ClientFactory, ContactsClient
from tests.support.contracts import ContactOut, ContactPageOut, MessageOut
from tests.support.openapi_contract import OpenApiContract

pytestmark = pytest.mark.contract


@pytest.mark.smoke
def test_health_needs_no_token(client_as: ClientFactory, contract: OpenApiContract) -> None:
    response = client_as(None).request("GET", "/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    contract.assert_conforms(response)


@pytest.mark.smoke
def test_list_contacts(api: ContactsClient, contract: OpenApiContract) -> None:
    response = api.list_contacts()

    assert response.status_code == 200
    contract.assert_conforms(response)
    page = ContactPageOut.model_validate(response.json())
    assert [c.name for c in page.items] == ["Ada Lovelace", "Grace Hopper", "Margaret Hamilton"]
    assert page.next_cursor is None


def test_pagination_walks_every_contact_once(api: ContactsClient, contract: OpenApiContract) -> None:
    for i in range(4):
        api.create_contact(f"Person {i}", f"p{i}@example.com")

    seen: list[str] = []
    cursor = None
    while True:
        response = api.list_contacts(limit=2, cursor=cursor)
        contract.assert_conforms(response)
        page = ContactPageOut.model_validate(response.json())
        assert len(page.items) <= 2
        seen += [c.id for c in page.items]
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert seen == ["c_1", "c_2", "c_3", "c_5", "c_6", "c_7", "c_8"]  # c_4 belongs to bob


@pytest.mark.smoke
def test_create_contact(api: ContactsClient, contract: OpenApiContract) -> None:
    response = api.create_contact("Mary Jackson", "mary@example.com", "+15551234567")

    assert response.status_code == 201
    contract.assert_conforms(response)
    contact = ContactOut.model_validate(response.json())
    assert response.headers["Location"] == f"/contacts/{contact.id}"
    assert (contact.name, contact.email, contact.phone) == ("Mary Jackson", "mary@example.com", "+15551234567")


def test_get_contact(api: ContactsClient, contract: OpenApiContract, ada: dict[str, str]) -> None:
    response = api.get_contact(ada["id"])

    assert response.status_code == 200
    contract.assert_conforms(response)
    assert ContactOut.model_validate(response.json()).model_dump(include=set(ada)) == ada


def test_create_read_update_delete(api: ContactsClient, contract: OpenApiContract, new_contact: dict[str, Any]) -> None:
    contact_id = new_contact["id"]

    updated = api.update_contact(contact_id, phone="+15550001111")
    assert updated.status_code == 200
    contract.assert_conforms(updated)
    assert updated.json()["phone"] == "+15550001111"
    assert updated.json()["updated_at"] > new_contact["updated_at"]

    deleted = api.delete_contact(contact_id)
    assert deleted.status_code == 204
    contract.assert_conforms(deleted)

    assert api.get_contact(contact_id).status_code == 404


def test_send_message(api: ContactsClient, contract: OpenApiContract, ada: dict[str, str]) -> None:
    response = api.send_message(ada["id"], "See you at 10.", idempotency_key="msg-1")

    assert response.status_code == 201
    contract.assert_conforms(response)
    message = MessageOut.model_validate(response.json())
    assert (message.contact_id, message.body) == (ada["id"], "See you at 10.")
    assert "Idempotent-Replayed" not in response.headers


def test_retry_with_same_idempotency_key_does_not_send_twice(api: ContactsClient, contract: OpenApiContract) -> None:
    first = api.send_message("c_1", "Hello", idempotency_key="retry-1")
    retry = api.send_message("c_1", "Hello", idempotency_key="retry-1")

    assert retry.status_code == 201
    contract.assert_conforms(retry)
    assert retry.headers["Idempotent-Replayed"] == "true"
    assert retry.json() == first.json()  # same message id: nothing was sent the second time
