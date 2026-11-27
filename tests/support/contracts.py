"""Consumer-side contract models, written by hand from the consumer's point of view.

These are deliberately *not* imported from ``app.models``: if the tests reused the
provider's own models, a breaking change in them would change the test too, and
nothing would fail. ``extra="forbid"`` makes an undocumented field fail loudly.

(A production consumer would usually use ``extra="ignore"``, the "tolerant reader"
pattern, so the provider can add fields. Here the strictness checks the provider.)
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Strict = ConfigDict(extra="forbid", strict=True)
IsoTimestamp = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


class ContactOut(BaseModel):
    model_config = Strict
    id: str = Field(pattern=r"^c_\d+$")
    name: str
    email: str
    phone: str | None = None
    created_at: str = IsoTimestamp
    updated_at: str = IsoTimestamp


class ContactPageOut(BaseModel):
    model_config = Strict
    items: list[ContactOut]
    next_cursor: str | None


class MessageOut(BaseModel):
    model_config = Strict
    id: str = Field(pattern=r"^m_\d+$")
    contact_id: str
    body: str
    created_at: str = IsoTimestamp


class FieldErrorOut(BaseModel):
    model_config = Strict
    detail: str
    pointer: str | None = None
    parameter: str | None = None


class ProblemOut(BaseModel):
    """RFC 9457. The consumer switches on `type`, so it is checked against a closed list."""

    model_config = Strict
    type: Literal[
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
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    errors: list[FieldErrorOut] | None = None
