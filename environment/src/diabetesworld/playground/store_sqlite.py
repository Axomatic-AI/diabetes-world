"""SQLite implementation of diabetesworld.playground.store.Store. One transaction per commit; expiry is respected on read."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from diabetesworld.playground.store import CommitResult, Doc, Require, Write

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
  owner TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, parent TEXT, seq INTEGER NOT NULL,
  body TEXT NOT NULL, expires_at TEXT, written INTEGER NOT NULL, PRIMARY KEY(owner, kind, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS docs_parent ON docs(owner, kind, parent, seq);
CREATE INDEX IF NOT EXISTS docs_written ON docs(owner, kind, written);
CREATE TABLE IF NOT EXISTS ops(
  owner TEXT NOT NULL, op_id TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL,
  PRIMARY KEY(owner, op_id)) WITHOUT ROWID;
"""


def _expired(expires_at: Optional[str]) -> bool:
    if not expires_at:
        return False
    t = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc)


class SqliteStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _get(self, owner: str, kind: str, id: str) -> Optional[Doc]:
        r = self._db.execute("SELECT parent, seq, body, expires_at FROM docs WHERE owner=? AND kind=? AND id=?",
                             (owner, kind, id)).fetchone()
        if r is None or _expired(r[3]):
            return None
        return Doc(kind, id, json.loads(r[2]), r[0], r[1], r[3])

    def get(self, owner: str, kind: str, id: str) -> Optional[Doc]:
        with self._lock:
            return self._get(owner, kind, id)

    def query(self, owner: str, kind: str, *, parent: Optional[str] = None, limit: Optional[int] = None,
              newest_first: bool = False) -> list[Doc]:
        sql, args = "SELECT id, parent, seq, body, expires_at FROM docs WHERE owner=? AND kind=?", [owner, kind]
        if parent is not None:
            sql, args = sql + " AND parent=?", args + [parent]
        direction = "DESC" if newest_first else "ASC"
        order = f"seq {direction}, written {direction}" if parent is not None else f"written {direction}"
        with self._lock:
            rows = self._db.execute(f"{sql} ORDER BY {order}", args).fetchall()
        live = [r for r in rows if not _expired(r[4])][:limit]
        return [Doc(kind, r[0], json.loads(r[3]), r[1], r[2], r[4]) for r in live]

    def get_op(self, owner: str, op_id: str) -> Optional[dict]:
        with self._lock:
            return self._op(owner, op_id)

    def _op(self, owner: str, op_id: str) -> Optional[dict]:
        r = self._db.execute("SELECT digest, result FROM ops WHERE owner=? AND op_id=?", (owner, op_id)).fetchone()
        return None if r is None else {"digest": r[0], "result": json.loads(r[1])}

    def _holds(self, owner: str, q: Require) -> bool:
        doc = self._get(owner, q.kind, q.id)
        if q.check == "absent":
            return doc is None
        return doc is not None and (q.check == "present" or doc.body.get("revision") == q.value)

    def commit(self, owner: str, op_id: str, op_digest: str, requires: list[Require], writes: list[Write],
               result: dict) -> CommitResult:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                out = self._commit(owner, op_id, op_digest, requires, writes, result)
                self._db.execute("COMMIT" if out.status == "committed" else "ROLLBACK")
                return out
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _commit(self, owner, op_id, op_digest, requires, writes, result) -> CommitResult:
        op = self._op(owner, op_id)
        if op is not None:
            same = op["digest"] == op_digest
            return CommitResult("duplicate" if same else "op_conflict", op["result"] if same else {})
        for q in requires:
            if not self._holds(owner, q):
                return CommitResult("precondition_failed", failed=q)
        n = self._db.execute("SELECT COALESCE(MAX(written), 0) FROM docs WHERE owner=?", (owner,)).fetchone()[0]
        for w in writes:
            d, n = w.doc, n + 1
            if w.op == "merge":
                old = self._get(owner, d.kind, d.id)
                if old is None:
                    raise KeyError(f"merge on a missing {d.kind}")
                d = Doc(d.kind, d.id, {**old.body, **d.body}, old.parent, old.seq, d.expires_at or old.expires_at)
            self._db.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?,?,?,?,?)",
                             (owner, d.kind, d.id, d.parent, d.seq,
                              json.dumps(d.body, ensure_ascii=False, separators=(",", ":")), d.expires_at, n))
        self._db.execute("INSERT INTO ops VALUES(?,?,?,?)", (owner, op_id, op_digest, json.dumps(result)))
        return CommitResult("committed", result)

    def purge_owner(self, owner: str) -> int:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                n = self._db.execute("DELETE FROM docs WHERE owner=?", (owner,)).rowcount
                self._db.execute("DELETE FROM ops WHERE owner=?", (owner,))
                self._db.execute("COMMIT")
                return n
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
