"""Fixtures for the Requests + pytest layer."""

from collections.abc import Callable
from typing import Any

import pytest

from app.store import Tokens
from tests.conftest import LiveServer
from tests.support.client import ClientFactory, ContactsClient


@pytest.fixture(autouse=True)
def fresh_data(live_server: LiveServer) -> None:
    """Every test starts from the same seed data: no order dependence, no leaks."""
    live_server.store.reset()


@pytest.fixture
def client_as(live_server: LiveServer, make_client: Callable[..., Any]) -> ClientFactory:
    """Factory for a client authenticated with any token (or none)."""

    def factory(token: str | None) -> ContactsClient:
        client: ContactsClient = make_client(live_server.base_url, token)
        return client

    return factory


@pytest.fixture
def api(client_as: ClientFactory) -> ContactsClient:
    """The usual caller: alice, with every scope."""
    return client_as(Tokens.ALICE)


@pytest.fixture
def ada() -> dict[str, str]:
    """A seeded contact that every test can rely on (see app/store.py)."""
    return {"id": "c_1", "name": "Ada Lovelace", "email": "ada@example.com", "phone": "+442071234567"}


@pytest.fixture
def new_contact(api: ContactsClient) -> dict[str, Any]:
    """A contact created through the API, for tests that change or delete one."""
    response = api.create_contact("Mary Jackson", "mary@example.com")
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body
