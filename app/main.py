"""The Contacts API: a small FastAPI app used as the system under test.

Run it with ``uv run uvicorn app.main:app`` and open http://127.0.0.1:8000/docs
for Swagger UI. The OpenAPI document is served at ``/openapi.json``.
"""

import base64
import json
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.openapi.utils import get_openapi

from app import problems
from app.auth import Authorize, Principal, current_principal
from app.models import (
    Contact,
    ContactCreate,
    ContactPage,
    ContactUpdate,
    FieldError,
    Message,
    MessageCreate,
    Problem,
)
from app.store import ContactRecord, IdempotencyRecord, Store, iso, seeded_store

PROBLEM_DESCRIPTIONS = {
    400: "The request could not be read (malformed JSON or a missing required header).",
    401: "Missing, unknown or expired bearer token.",
    403: "The token is valid but lacks the required scope.",
    404: "No such resource for this caller.",
    409: "The request conflicts with current state (for example a duplicate email).",
    422: "The request was readable but its content is invalid.",
    500: "Unexpected server error. Never includes internal details.",
}


def secured(scope: str, *statuses: int, success: dict[str, Any] | None = None) -> dict[str, Any]:
    """Route options every operation shares.

    One place states the required scope, so the check that enforces it and the
    OpenAPI document that publishes it cannot disagree. ``success`` adds headers or
    links to the 201 response, which FastAPI cannot infer from type hints.
    """
    responses: dict[int | str, Any] = {}
    # 422 is listed everywhere because FastAPI documents it for any operation with
    # parameters; we replace its default schema with our Problem shape.
    for status in sorted({401, 403, 422, 500, *statuses}):
        response: dict[str, Any] = {
            "description": PROBLEM_DESCRIPTIONS[status],
            "content": {problems.PROBLEM_JSON: {"schema": {"$ref": "#/components/schemas/Problem"}}},
        }
        if status in (401, 403):
            response["headers"] = {"WWW-Authenticate": {"required": True, "schema": {"type": "string"}}}
        responses[status] = response
    return {
        "dependencies": [Depends(Authorize(scope)), Depends(reject_unknown_query_params)],
        # Fields we never set (an absent phone) are left out of the JSON, as the schema says.
        # This used to be exclude_none, which also dropped `next_cursor: null`, a required
        # field. The contract tests caught that.
        "response_model_exclude_unset": True,
        "responses": responses,
        # OpenAPI 3.1 allows "roles" for non-OAuth schemes; we list the token scope there.
        "openapi_extra": {
            "security": [{"bearerAuth": [scope]}],
            **({"responses": {"201": success}} if success else {}),
        },
    }


def reject_unknown_query_params(request: Request) -> None:
    """422 for query parameters the operation does not declare, e.g. a typo like ?limt=5.

    Silently ignoring them would make the typo look like it worked.
    """
    known = {param.alias for param in request.scope["route"].dependant.query_params}
    unknown = sorted(set(request.query_params) - known)
    if unknown:
        raise problems.validation([FieldError(parameter=name, detail="is not a known parameter") for name in unknown])


Me = Annotated[Principal, Depends(current_principal)]

# Links tell Schemathesis (and readers) how operations connect: the id returned by
# createContact can be used in the other operations. Schemathesis' stateful tests follow them.
CREATED_LINKS = {
    name: {"operationId": op, "parameters": {"contact_id": "$response.body#/id"}}
    for name, op in [
        ("GetContact", "getContact"),
        ("UpdateContact", "updateContact"),
        ("DeleteContact", "deleteContact"),
        ("SendMessage", "sendMessage"),
    ]
}


def get_store(request: Request) -> Store:
    store: Store = request.app.state.store
    return store


Db = Annotated[Store, Depends(get_store)]


def to_contact(record: ContactRecord) -> Contact:
    """Map a stored record to the public shape. `owner_id` stays internal."""
    fields = {k: v for k, v in vars(record).items() if k != "owner_id" and v is not None}
    return Contact(**fields)


def find_contact(store: Store, me: Principal, contact_id: str) -> ContactRecord:
    contact = store.get_contact(me.user_id, contact_id)
    if contact is None:
        raise problems.not_found(f"Contact {contact_id} was not found.")
    return contact


# The cursor is opaque to clients. Internally it is the last id of the previous page.
def encode_cursor(contact_id: str) -> str:
    return base64.urlsafe_b64encode(contact_id.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> str:
    try:
        value = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except ValueError:
        value = ""
    if not (value.startswith("c_") and value[2:].isdigit()):
        raise problems.validation([FieldError(parameter="cursor", detail="is not a valid cursor")])
    return value


def create_app(store: Store | None = None) -> FastAPI:
    app = FastAPI(
        title="Contacts API",
        version="1.0.0",
        summary="A small demo API used as the system under test for contract testing.",
        license_info={"name": "MIT", "identifier": "MIT"},
    )
    app.state.store = store or seeded_store()
    problems.install_problem_handlers(app)

    @app.get("/health", operation_id="health", tags=["ops"], openapi_extra={"security": []})
    def health() -> dict[str, str]:
        """Liveness check. No token needed."""
        return {"status": "ok"}

    @app.get(
        "/contacts", operation_id="listContacts", response_model=ContactPage, tags=["contacts"],
        **secured("contacts:read", 422),
    )  # fmt: skip
    def list_contacts(
        me: Me,
        db: Db,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(min_length=1, description="Copied from `next_cursor`.")] = None,
    ) -> ContactPage:
        """List the caller's contacts, oldest first, with cursor pagination."""
        items, has_more = db.list_contacts(me.user_id, decode_cursor(cursor) if cursor else None, limit)
        next_cursor = encode_cursor(items[-1].id) if has_more and items else None
        return ContactPage(items=[to_contact(c) for c in items], next_cursor=next_cursor)

    @app.post(
        "/contacts", operation_id="createContact", status_code=201, response_model=Contact, tags=["contacts"],
        **secured("contacts:write", 400, 409, 422, success={
            "headers": {"Location": {"required": True, "schema": {"type": "string"}}},
            "links": CREATED_LINKS,
        }),
    )  # fmt: skip
    def create_contact(me: Me, db: Db, body: ContactCreate, response: Response) -> Contact:
        """Create a contact. Emails are unique per user (case-insensitive)."""
        if db.email_taken(me.user_id, body.email):
            raise problems.conflict(f"A contact with email {body.email} already exists.")
        contact = to_contact(db.create_contact(me.user_id, body.name, body.email, body.phone))
        response.headers["Location"] = f"/contacts/{contact.id}"
        return contact

    @app.get(
        "/contacts/{contact_id}", operation_id="getContact", response_model=Contact, tags=["contacts"],
        **secured("contacts:read", 404),
    )  # fmt: skip
    def get_contact(me: Me, db: Db, contact_id: str) -> Contact:
        """Get one contact."""
        return to_contact(find_contact(db, me, contact_id))

    @app.patch(
        "/contacts/{contact_id}", operation_id="updateContact", response_model=Contact, tags=["contacts"],
        **secured("contacts:write", 400, 404, 409, 422),
    )  # fmt: skip
    def update_contact(me: Me, db: Db, contact_id: str, body: ContactUpdate) -> Contact:
        """Change some fields of a contact."""
        changes = body.model_dump(exclude_unset=True)
        # The schema publishes minProperties: 1, but Pydantic does not enforce it, so check here.
        if not changes:
            raise problems.validation([FieldError(pointer="", detail="must have at least one property")])
        contact = find_contact(db, me, contact_id)
        if "email" in changes and db.email_taken(me.user_id, changes["email"], except_id=contact.id):
            raise problems.conflict(f"A contact with email {changes['email']} already exists.")
        for name, value in changes.items():
            setattr(contact, name, value)
        contact.updated_at = iso(db.clock())
        return to_contact(contact)

    @app.delete(
        "/contacts/{contact_id}", operation_id="deleteContact", status_code=204, response_class=Response,
        tags=["contacts"], **secured("contacts:write", 404),
    )  # fmt: skip
    def delete_contact(me: Me, db: Db, contact_id: str) -> Response:
        """Delete a contact."""
        del db.contacts[find_contact(db, me, contact_id).id]
        return Response(status_code=204)

    @app.post(
        "/contacts/{contact_id}/messages", operation_id="sendMessage", status_code=201, response_model=Message,
        tags=["messages"],
        **secured("messages:write", 400, 404, 422, success={"headers": {"Idempotent-Replayed": {
            "required": False,
            "description": "Present and `true` when this response is a replay.",
            "schema": {"type": "string", "enum": ["true"]},
        }}}),
    )  # fmt: skip
    def send_message(
        me: Me,
        db: Db,
        contact_id: str,
        body: MessageCreate,
        response: Response,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    ) -> Message:
        """Send a message. Retrying with the same Idempotency-Key and body does not send it twice.

        Follows draft-ietf-httpapi-idempotency-key-header: same key and same body replays
        the stored response; same key with a different body is a 422. Only successful
        sends are stored, so a failed request can be retried with the same key.
        """
        fingerprint = json.dumps([contact_id, body.body])
        previous = db.idempotency.get((me.user_id, idempotency_key))
        if previous:
            if previous.fingerprint != fingerprint:
                raise problems.idempotency_key_reused()
            response.headers["Idempotent-Replayed"] = "true"
            return Message(**vars(previous.message))

        contact = find_contact(db, me, contact_id)
        message = db.create_message(contact.id, body.body)
        db.idempotency[(me.user_id, idempotency_key)] = IdempotencyRecord(fingerprint, message)
        return Message(**vars(message))

    def openapi() -> dict[str, Any]:
        """FastAPI's generated document, plus the pieces it cannot infer on its own."""
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title, version=app.version, summary=app.summary,
                license_info=app.license_info, routes=app.routes,
            )  # fmt: skip
            components = schema.setdefault("components", {})
            # Problem is only referenced from hand-written responses, so add it explicitly.
            problem_schema = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
            components["schemas"].update(problem_schema.pop("$defs", {}))
            components["schemas"]["Problem"] = problem_schema
            components["securitySchemes"] = {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "Opaque bearer token. Try `alice-token` in Swagger UI's Authorize dialog.",
                }
            }
            # FastAPI adds its own HTTPValidationError schemas we never return.
            for unused in ("HTTPValidationError", "ValidationError"):
                components["schemas"].pop(unused, None)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
    return app


app = create_app()
