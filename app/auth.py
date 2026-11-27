"""Bearer-token authentication (RFC 6750) and scope checks."""

import re
from dataclasses import dataclass

from fastapi import Request

from app import problems
from app.store import Store

# The scheme name is case-insensitive (RFC 9110 section 11.1).
BEARER = re.compile(r"^Bearer\s+(\S+)$", re.IGNORECASE)


@dataclass(frozen=True)
class Principal:
    user_id: str
    scopes: frozenset[str]


class Authorize:
    """A FastAPI dependency: ``Depends(Authorize("contacts:read"))``.

    The order is part of the contract:
      1. no or malformed header   -> 401 (no error code in the challenge)
      2. unknown or expired token -> 401 invalid_token
      3. missing scope            -> 403 insufficient_scope
    Route dependencies run before body and header validation, so an anonymous
    caller learns nothing about the request schema.
    """

    def __init__(self, scope: str) -> None:
        self.scope = scope

    def __call__(self, request: Request) -> None:
        store: Store = request.app.state.store
        match = BEARER.match(request.headers.get("authorization", ""))
        if not match:
            raise problems.missing_token()
        token = store.tokens.get(match.group(1))
        if token is None:
            raise problems.invalid_token("The token is not recognized.")
        if token.expires_at <= store.clock():
            raise problems.invalid_token("The token has expired.")
        if self.scope not in token.scopes:
            raise problems.insufficient_scope(self.scope)
        request.state.principal = Principal(token.user_id, token.scopes)


def current_principal(request: Request) -> Principal:
    """The caller, as established by ``Authorize`` (which always runs first)."""
    principal: Principal = request.state.principal
    return principal
