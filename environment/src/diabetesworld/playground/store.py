"""Durable store interface for saved cases (implemented on a local SQLite file).

Documents are JSON objects addressed by (owner, kind, id). `owner` is a fixed local namespace and is never
taken from a request body. One primitive, `commit`, makes every mutation atomic and idempotent.

Kinds: case | receipt | decision | comparison | job | unit. A decision has id "<case_id>:<turn:02d>" and
parent = case_id. A receipt body is {"text": <exact JSON text of private_receipt()>} and must round-trip byte
for byte. A case body carries "revision" (int), which `Require.revision` compares.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional, Protocol


@dataclass(frozen=True)
class Doc:
    kind: str
    id: str
    body: dict
    parent: Optional[str] = None        # for query(parent=...)
    seq: int = 0                        # order within a parent
    expires_at: Optional[str] = None    # ISO-8601 UTC; reads treat an expired doc as absent


@dataclass(frozen=True)
class Require:
    """Precondition checked inside the transaction."""
    check: Literal["revision", "absent", "present"]
    kind: str
    id: str
    value: Optional[int] = None         # expected body["revision"] for check="revision"


@dataclass(frozen=True)
class Write:
    op: Literal["put", "merge"]         # merge = shallow update of body keys on an existing doc
    doc: Doc


@dataclass(frozen=True)
class CommitResult:
    status: Literal["committed", "duplicate", "op_conflict", "precondition_failed"]
    result: dict = field(default_factory=dict)   # the small result recorded with the op (ids, revision)
    failed: Optional[Require] = None


class Store(Protocol):
    def get(self, owner: str, kind: str, id: str) -> Optional[Doc]: ...

    def query(self, owner: str, kind: str, *, parent: Optional[str] = None, limit: Optional[int] = None,
              newest_first: bool = False) -> list[Doc]:
        """Docs of one kind; with `parent`, ordered by seq, otherwise by last write time."""

    def get_op(self, owner: str, op_id: str) -> Optional[dict]:
        """{"digest": str, "result": dict} for a committed op, else None."""

    def commit(self, owner: str, op_id: str, op_digest: str, requires: list[Require], writes: list[Write],
               result: dict) -> CommitResult:
        """In ONE transaction: if op_id exists with the same digest -> duplicate (recorded result, no write);
        with another digest -> op_conflict; if any Require fails -> precondition_failed (no write); else apply
        every write, record the op and return committed. Never call the simulator inside it."""

    def purge_owner(self, owner: str) -> int:
        """Delete this owner's documents and ops only. Returns the number removed."""
