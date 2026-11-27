"""Pydantic models for the API's requests and responses.

FastAPI uses these models three ways: to validate requests, to shape responses
(``response_model``), and to generate the OpenAPI document served at ``/openapi.json``.
So these classes *are* the provider's side of the contract.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ContactId = Annotated[str, Field(pattern=r"^c_[0-9]+$", examples=["c_1"])]
Name = Annotated[str, Field(min_length=1, max_length=100)]
# A deliberately simple email rule. The point is that the spec states the rule and the
# API enforces the same one, not to implement RFC 5322.
# No `\s` here: in JSON Schema (ECMA-262 regex) and in Pydantic's Rust regex engine,
# `\s` matches different characters (e.g. U+0085), so the spec and the server would
# disagree. Schemathesis found that; an explicit ASCII class means the same in both.
Email = Annotated[str, Field(pattern=r"^[^@ \t\r\n]+@[^@ \t\r\n]+\.[^@ \t\r\n]+$", max_length=254)]
Phone = Annotated[str, Field(pattern=r"^\+[1-9][0-9]{1,14}$", description="E.164 phone number.")]


def _omit_instead_of_null(schema: dict[str, Any]) -> None:
    """Publish an optional field as "may be left out" rather than "may be null".

    Pydantic documents ``X | None = None`` as ``anyOf: [X, null]``. This API never
    sends or accepts null for these fields, so the published schema keeps only X.
    """
    schema.update(next(s for s in schema.pop("anyOf") if s.get("type") != "null"))
    schema.pop("default", None)


def optional(**kwargs: Any) -> Any:
    return Field(None, json_schema_extra=_omit_instead_of_null, **kwargs)


def _reject_null(value: object) -> object:
    if value is None:
        raise ValueError("must not be null")
    return value


# extra="forbid": unknown request fields are rejected, and appear in the schema as
# additionalProperties: false.
Strict = ConfigDict(extra="forbid")


class ContactCreate(BaseModel):
    model_config = Strict
    name: Name
    email: Email
    phone: Phone | None = optional()

    _not_null = field_validator("phone", mode="before")(_reject_null)


class ContactUpdate(BaseModel):
    """Every field is optional, but at least one must be sent, and none may be null."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 1})
    name: Name | None = optional()
    email: Email | None = optional()
    phone: Phone | None = optional()

    _not_null = field_validator("name", "email", "phone", mode="before")(_reject_null)


class Contact(BaseModel):
    model_config = Strict
    id: ContactId
    name: Name
    email: Email
    phone: Phone | None = optional()
    created_at: str = Field(json_schema_extra={"format": "date-time"})
    updated_at: str = Field(json_schema_extra={"format": "date-time"})


class ContactPage(BaseModel):
    model_config = Strict
    items: list[Contact]
    next_cursor: str | None = Field(description="Pass as `cursor` to get the next page. Null on the last page.")


class MessageCreate(BaseModel):
    model_config = Strict
    body: str = Field(min_length=1, max_length=1000)


class Message(BaseModel):
    model_config = Strict
    id: str = Field(pattern=r"^m_[0-9]+$")
    contact_id: str
    body: str
    created_at: str = Field(json_schema_extra={"format": "date-time"})


class FieldError(BaseModel):
    model_config = Strict
    detail: str
    pointer: str | None = optional(description="JSON Pointer into the request body.")
    parameter: str | None = optional(description="Name of the query or header parameter.")


PROBLEM_BASE = "https://contacts.example/problems/"
ProblemType = Literal[
    "https://contacts.example/problems/bad-request",
    "https://contacts.example/problems/unauthorized",
    "https://contacts.example/problems/forbidden",
    "https://contacts.example/problems/not-found",
    "https://contacts.example/problems/conflict",
    "https://contacts.example/problems/validation-error",
    "https://contacts.example/problems/idempotency-key-reused",
    "https://contacts.example/problems/method-not-allowed",
    "https://contacts.example/problems/internal-error",
]


class Problem(BaseModel):
    """RFC 9457 problem details. `type` is a closed list so clients can switch on it."""

    model_config = Strict
    type: ProblemType
    title: str
    status: int = Field(ge=400, le=599)
    detail: str | None = optional()
    instance: str | None = optional()
    errors: list[FieldError] | None = optional()
