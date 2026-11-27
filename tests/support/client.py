"""A small typed client for the Contacts API, built on ``requests.Session``.

Tests use it instead of raw ``requests.get(...)`` calls so that the base URL,
the auth header, timeouts and retries are set in one place.
"""

from collections.abc import Callable
from typing import Any

import requests
from requests import PreparedRequest, Response
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# (connect, read) timeouts in seconds. Without a timeout, a hung server hangs the suite.
DEFAULT_TIMEOUT = (3.05, 10)

# Retry only transient gateway errors, and only for methods that are safe to repeat.
# POST and PATCH are left out: retrying them could create a second contact. (POST
# /messages is safe to retry by design, because it takes an Idempotency-Key, but the
# client stays conservative and lets the caller decide.)
RETRY = Retry(
    total=3,
    backoff_factor=0.2,
    status_forcelist=(502, 503, 504),
    allowed_methods=frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"}),
    raise_on_status=False,  # hand the last response back to the test instead of raising
)


class ApiClient:
    """Base URL, auth header, timeouts, retries, and a record of every request sent."""

    def __init__(self, base_url: str, token: str | None = None, timeout: tuple[float, float] = DEFAULT_TIMEOUT):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.mount("http://", HTTPAdapter(max_retries=RETRY))
        self.session.mount("https://", HTTPAdapter(max_retries=RETRY))
        self.session.headers["Accept"] = "application/json"
        if token is not None:
            self.session.headers["Authorization"] = f"Bearer {token}"
        # Every request this client sent, so a failing test can print curl reproductions.
        self.sent: list[PreparedRequest] = []

    def request(self, method: str, path: str, **kwargs: Any) -> Response:
        kwargs.setdefault("timeout", self.timeout)
        response = self.session.request(method, f"{self.base_url}{path}", **kwargs)
        self.sent.append(response.request)
        return response

    def close(self) -> None:
        self.session.close()


class ContactsClient(ApiClient):
    """One method per operation in the Contacts API spec.

    Methods return the raw Response: contract tests need the status code and
    headers, not just the parsed body.
    """

    def list_contacts(self, limit: int | None = None, cursor: str | None = None) -> Response:
        params = {k: v for k, v in {"limit": limit, "cursor": cursor}.items() if v is not None}
        return self.request("GET", "/contacts", params=params)

    def create_contact(self, name: str, email: str, phone: str | None = None) -> Response:
        body = {"name": name, "email": email} | ({"phone": phone} if phone else {})
        return self.request("POST", "/contacts", json=body)

    def get_contact(self, contact_id: str) -> Response:
        return self.request("GET", f"/contacts/{contact_id}")

    def update_contact(self, contact_id: str, **changes: Any) -> Response:
        return self.request("PATCH", f"/contacts/{contact_id}", json=changes)

    def delete_contact(self, contact_id: str) -> Response:
        return self.request("DELETE", f"/contacts/{contact_id}")

    def send_message(self, contact_id: str, body: str, idempotency_key: str | None) -> Response:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key is not None else {}
        return self.request("POST", f"/contacts/{contact_id}/messages", json={"body": body}, headers=headers)


# The type of the `client_as` fixture: token (or None) -> client.
ClientFactory = Callable[[str | None], ContactsClient]
