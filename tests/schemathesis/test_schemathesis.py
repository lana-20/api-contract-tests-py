"""Property-based testing generated from the OpenAPI document.

Schemathesis reads /openapi.json and, for every operation, generates many requests:
valid ones (which should succeed) and invalid ones (which should be rejected with a
4xx, never a 500). It checks each response against the documented status codes,
headers, content types and schemas. A failure prints a curl command to reproduce it.
"""

from typing import Any

import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis import Case
from schemathesis.schemas import BaseSchema

from app.main import encode_cursor
from app.store import Tokens
from tests.conftest import LiveServer

AUTH = {"Authorization": f"Bearer {Tokens.ALICE}"}
REAL_CURSOR = encode_cursor("c_1")

schema = schemathesis.pytest.from_fixture("api_schema")

# A small, fixed budget keeps CI fast and predictable. Hypothesis remembers failing
# examples in .hypothesis/ and tries them first next time.
FAST = settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def use_a_real_cursor(case: Case[Any]) -> None:
    """The pagination cursor is opaque: any non-empty string is schema-valid, but only
    values the server issued are accepted. No schema can express that, so a generated
    non-empty cursor is swapped for a real one (the cursor that follows c_1).

    An empty cursor is left alone: that is the schema-invalid value a negative case sends."""
    if isinstance(case.query, dict) and isinstance(case.query.get("cursor"), str) and case.query["cursor"]:
        case.query["cursor"] = REAL_CURSOR


@schema.parametrize()
@FAST
def test_every_operation_conforms_to_the_spec(case: Case[Any], live_server: LiveServer) -> None:
    # Reset before every generated example, not just every test: otherwise examples share
    # state (e.g. a reused Idempotency-Key) and results depend on the order they ran in.
    live_server.store.reset()

    # Runs Schemathesis' default checks: no 5xx, documented status codes, headers,
    # content types, response schemas, invalid data rejected, valid data accepted,
    # and "ignored auth" (the endpoint really rejects requests without our token).
    use_a_real_cursor(case)
    case.call_and_validate(headers=AUTH)


def test_stateful_workflows(api_schema: BaseSchema, live_server: LiveServer) -> None:
    """Chain calls using the OpenAPI links on createContact (create -> get/update/delete/message).

    This finds bugs no single request shows, e.g. a deleted contact that can still be read.
    """

    class Workflow(api_schema.as_state_machine()):  # type: ignore[misc]
        def setup(self) -> None:
            # Each scenario starts from the seed data, so Hypothesis can replay it exactly.
            live_server.store.reset()

        def before_call(self, case: Case[Any]) -> None:
            use_a_real_cursor(case)

        def get_call_kwargs(self, case: Case[Any]) -> dict[str, object]:
            return {"headers": AUTH}

    Workflow.run(settings=settings(max_examples=25, stateful_step_count=6, deadline=None))
