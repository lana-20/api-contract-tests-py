"""Fixtures for the Schemathesis layer."""

import pytest
import schemathesis
from schemathesis.schemas import BaseSchema

from tests.conftest import LiveServer


@pytest.fixture
def api_schema(live_server: LiveServer) -> BaseSchema:
    """Load the spec the way a client would: over HTTP from /openapi.json.

    Function scope on purpose: each generated test starts from fresh seed data.
    """
    live_server.store.reset()
    return schemathesis.openapi.from_url(f"{live_server.base_url}/openapi.json")
