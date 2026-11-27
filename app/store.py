"""An in-memory store with fixed seed data and a controllable clock.

Tests call ``reset()`` before each test, so every test starts from the same data
and no test can see another test's writes.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

Clock = Callable[[], datetime]


def stepping_clock(start: datetime = datetime(2026, 1, 1, tzinfo=UTC)) -> Clock:
    """A clock that moves forward one second per call: deterministic, but never repeats."""
    current = start

    def now() -> datetime:
        nonlocal current
        value = current
        current += timedelta(seconds=1)
        return value

    return now


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Token:
    user_id: str
    scopes: frozenset[str]
    expires_at: datetime


@dataclass
class ContactRecord:
    id: str
    owner_id: str  # internal: must never appear in a response
    name: str
    email: str
    phone: str | None
    created_at: str
    updated_at: str


@dataclass
class MessageRecord:
    id: str
    contact_id: str
    body: str
    created_at: str


@dataclass
class IdempotencyRecord:
    fingerprint: str
    message: MessageRecord


ALL_SCOPES = frozenset({"contacts:read", "contacts:write", "messages:write"})


class Tokens:
    """The seeded tokens. Tests use these names instead of hard-coding strings."""

    ALICE = "alice-token"  # all scopes
    ALICE_READ_ONLY = "alice-read-only"  # contacts:read only
    ALICE_EXPIRED = "alice-expired"  # expired before the clock starts
    ALICE_NO_SCOPES = "alice-no-scopes"  # valid, but no scopes
    BOB = "bob-token"  # another user, all scopes


@dataclass
class Store:
    clock: Clock = field(default_factory=stepping_clock)
    tokens: dict[str, Token] = field(default_factory=dict)
    contacts: dict[str, ContactRecord] = field(default_factory=dict)
    messages: dict[str, MessageRecord] = field(default_factory=dict)
    idempotency: dict[tuple[str, str], IdempotencyRecord] = field(default_factory=dict)
    next_contact: int = 1
    next_message: int = 1

    def reset(self) -> None:
        """Back to exactly the seed data, including ids and the clock."""
        fresh = seeded_store()
        self.__dict__.update(fresh.__dict__)

    def list_contacts(self, owner_id: str, after_id: str | None, limit: int) -> tuple[list[ContactRecord], bool]:
        after = _number(after_id) if after_id else 0
        mine = sorted(
            (c for c in self.contacts.values() if c.owner_id == owner_id and _number(c.id) > after),
            key=lambda c: _number(c.id),
        )
        return mine[:limit], len(mine) > limit

    def get_contact(self, owner_id: str, contact_id: str) -> ContactRecord | None:
        contact = self.contacts.get(contact_id)
        # Another user's contact looks exactly like a missing one, so ids can't be probed.
        return contact if contact and contact.owner_id == owner_id else None

    def email_taken(self, owner_id: str, email: str, except_id: str | None = None) -> bool:
        return any(
            c.owner_id == owner_id and c.id != except_id and c.email.lower() == email.lower()
            for c in self.contacts.values()
        )

    def create_contact(self, owner_id: str, name: str, email: str, phone: str | None = None) -> ContactRecord:
        now = iso(self.clock())
        record = ContactRecord(f"c_{self.next_contact}", owner_id, name, email, phone, now, now)
        self.next_contact += 1
        self.contacts[record.id] = record
        return record

    def create_message(self, contact_id: str, body: str) -> MessageRecord:
        message = MessageRecord(f"m_{self.next_message}", contact_id, body, iso(self.clock()))
        self.next_message += 1
        self.messages[message.id] = message
        return message


def _number(contact_id: str) -> int:
    return int(contact_id.split("_")[1])


def seeded_store() -> Store:
    store = Store()
    far_future = datetime(2099, 1, 1, tzinfo=UTC)
    store.tokens = {
        Tokens.ALICE: Token("alice", ALL_SCOPES, far_future),
        Tokens.ALICE_READ_ONLY: Token("alice", frozenset({"contacts:read"}), far_future),
        Tokens.ALICE_EXPIRED: Token("alice", ALL_SCOPES, datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC)),
        Tokens.ALICE_NO_SCOPES: Token("alice", frozenset(), far_future),
        Tokens.BOB: Token("bob", ALL_SCOPES, far_future),
    }
    store.create_contact("alice", "Ada Lovelace", "ada@example.com", "+442071234567")
    store.create_contact("alice", "Grace Hopper", "grace@example.com")
    store.create_contact("alice", "Margaret Hamilton", "margaret@example.com")
    store.create_contact("bob", "Katherine Johnson", "katherine@example.com")
    return store
