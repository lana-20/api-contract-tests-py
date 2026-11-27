"""Shared fixtures and hooks.

Fixture scopes are chosen by cost and by what may be shared:
  - session:  the running server and the parsed spec (expensive, read-only)
  - function: data reset and API clients (cheap, and must not leak between tests)
Layer-specific fixtures live in each folder's own conftest.py.
"""

import socket
import threading
import time
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from typing import Any

import allure
import pytest
import requests
import uvicorn

from app.main import create_app
from app.store import Store
from tests.support.client import ApiClient, ContactsClient
from tests.support.curl import to_curl
from tests.support.openapi_contract import OpenApiContract

# Clients created during a test, kept on the test item so the failure hook can find them.
CLIENTS = pytest.StashKey[list[ApiClient]]()


@dataclass
class LiveServer:
    base_url: str
    store: Store


@pytest.fixture(scope="session")
def live_server() -> Iterator[LiveServer]:
    """The real app, served by uvicorn over real HTTP on a free port, for the whole session.

    Binding the socket ourselves (port 0 = "any free port") avoids races and port clashes
    when several runs or xdist workers start at once. The server runs in a background
    thread of this process, which also lets tests reset its in-memory store directly.
    """
    app = create_app()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    host, port = sock.getsockname()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()

    # Wait until uvicorn reports it is accepting connections. This is a bounded readiness
    # check, not a fixed sleep: it returns as soon as the server is up.
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.01)

    yield LiveServer(f"http://{host}:{port}", app.state.store)
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="session")
def contract(live_server: LiveServer) -> OpenApiContract:
    """The spec exactly as the server publishes it, loaded once from /openapi.json."""
    response = requests.get(f"{live_server.base_url}/openapi.json", timeout=5)
    response.raise_for_status()
    return OpenApiContract(response.json())


@pytest.fixture
def make_client(request: pytest.FixtureRequest) -> Iterator[Callable[..., Any]]:
    """Factory: ``make_client(base_url, token=..., cls=ContactsClient)``.

    Every client is registered on the test, so a failing test can print a curl
    reproduction of each request it sent, and is closed afterwards.
    """
    clients: list[ApiClient] = []
    request.node.stash[CLIENTS] = clients

    def factory(base_url: str, token: str | None = None, cls: type[ApiClient] = ContactsClient) -> ApiClient:
        client = cls(base_url, token)
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """When a test fails, attach a ready-to-run curl command for every request it sent.

    It goes to the terminal output (as a report section) and to Allure, with the
    bearer token replaced by $TOKEN. A developer can paste it and see the bug.
    """
    report: pytest.TestReport = yield
    if report.when == "call" and report.failed:
        sent = [r for client in item.stash.get(CLIENTS, []) for r in client.sent]
        if sent:
            commands = "\n\n".join(f"# request {i} of {len(sent)}\n{to_curl(r)}" for i, r in enumerate(sent, 1))
            text = (
                "# Set TOKEN to a valid token (alice-token for the demo API). The test server used a\n"
                "# random port; against `uv run uvicorn app.main:app`, use http://127.0.0.1:8000.\n"
                f"export TOKEN=...\n\n{commands}"
            )
            report.sections.append(("curl reproduction", text))
            allure.attach(text, name="curl reproduction", attachment_type=allure.attachment_type.TEXT)
    return report
