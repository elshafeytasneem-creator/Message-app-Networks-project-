"""SQLite access layer: connections, record types, and user lookups.

Owner: M4.

Design notes
------------
* One short-lived connection per call (``connection()``).  SQLite connections
  are cheap to open, and this keeps the module safe to call from any thread,
  which matters because FastAPI runs blocking work in a thread pool.
* ``PRAGMA foreign_keys = ON`` is set on every connection (SQLite resets it
  per connection).  WAL mode is enabled once per database file so readers do
  not block the writer.
* The database file is chosen in this order:
    1. ``configure(path)`` (used by tests and benchmarks),
    2. the ``CHAT_DB_PATH`` environment variable,
    3. ``DB_PATH`` from ``server/config.py``,
    4. ``"chat.db"``.
* ``":memory:"`` is supported as a "persistence off" mode.  It keeps a single
  shared connection (guarded by a lock) so data survives between calls, and
  is used for the persistence-on-vs-off comparison.
* The schema is created automatically the first time a path is used, so
  callers never have to remember to call ``init_db()`` (they may, harmlessly).
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
MEMORY = ":memory:"

# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class DuplicateUserError(Exception):
    """Raised when a username is already registered (REST: 409 DUPLICATE)."""


class UnknownUserError(Exception):
    """Raised when a named user does not exist (REST: 404 UNKNOWN_USER)."""


class UnknownGroupError(Exception):
    """Raised when a group id does not exist."""


# --------------------------------------------------------------------------
# Record types (immutable, safe to hand to other modules)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class UserRecord:
    """A user row.  The password hash is deliberately NOT included."""

    id: int
    username: str
    token: Optional[str] = None


@dataclass(frozen=True)
class GroupRecord:
    id: int
    name: str


@dataclass(frozen=True)
class MessageRecord:
    """A stored message, with usernames already resolved for the codecs."""

    seq: int
    msg_id: str
    sender_id: int
    recipient_id: Optional[int]
    group_id: Optional[int]
    payload: str
    created_at: str
    sender: str
    recipient: Optional[str]

    @property
    def is_group(self) -> bool:
        return self.group_id is not None

    def to_envelope(self) -> dict:
        """Server-to-client envelope exactly as docs/protocol_spec.md defines it.

        This is the dict M3's codecs encode, and the items inside ``sync_batch``.
        """
        if self.is_group:
            return {
                "type": "group_msg",
                "msg_id": self.msg_id,
                "seq": self.seq,
                "sender": self.sender,
                "group_id": self.group_id,
                "payload": self.payload,
                "created_at": self.created_at,
            }
        return {
            "type": "msg",
            "msg_id": self.msg_id,
            "seq": self.seq,
            "sender": self.sender,
            "recipient": self.recipient,
            "payload": self.payload,
            "created_at": self.created_at,
        }

    def to_rest(self) -> dict:
        """JSON shape returned by ``GET /api/history``."""
        out = {
            "seq": self.seq,
            "msg_id": self.msg_id,
            "sender": self.sender,
            "payload": self.payload,
            "created_at": self.created_at,
        }
        if self.is_group:
            out["group_id"] = self.group_id
        else:
            out["recipient"] = self.recipient
        return out


@dataclass(frozen=True)
class ExistingRecord(MessageRecord):
    """Returned by ``store_message`` when ``msg_id`` was already stored.

    It is a ``MessageRecord`` (the ORIGINAL row), so callers can resend the
    original ACK with ``record.seq``.  Check ``isinstance(rec, ExistingRecord)``
    to detect a retransmission.  ``rec.sender_id`` lets the caller reject a
    ``msg_id`` that collides with a different sender's message.
    """


# --------------------------------------------------------------------------
# Connection management
# --------------------------------------------------------------------------

_lock = threading.RLock()
_configured_path: Optional[str] = None
_initialised: set[str] = set()
_memory_conn: Optional[sqlite3.Connection] = None


def utc_now_iso() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SSZ`` (matches the protocol spec)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_db_path() -> str:
    """Resolve the active database path (see module docstring for the order)."""
    if _configured_path:
        return _configured_path
    env = os.environ.get("CHAT_DB_PATH")
    if env:
        return env
    try:  # imported lazily to avoid circular imports with the server package
        from server.config import DB_PATH  # type: ignore

        return DB_PATH
    except Exception:
        return "chat.db"


def configure(path: Optional[str]) -> None:
    """Point the module at a different database (``None`` restores defaults)."""
    global _configured_path, _memory_conn
    with _lock:
        if _memory_conn is not None:
            _memory_conn.close()
            _memory_conn = None
        _configured_path = str(path) if path else None
        _initialised.discard(MEMORY)


def _new_connection(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _apply_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    if "creator_id" not in {r[1] for r in conn.execute("PRAGMA table_info(groups)")}:
        conn.execute("ALTER TABLE groups ADD COLUMN creator_id INTEGER REFERENCES users(id)")
        conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")  # executescript may reset state


def init_db(path: Optional[str] = None) -> str:
    """Create tables/indexes if missing.  Idempotent.  Returns the path used."""
    path = str(path) if path else get_db_path()
    with _lock:
        if path == MEMORY:
            _get_memory_conn()
            return path
        conn = _new_connection(path)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            _apply_schema(conn)
            conn.commit()
        finally:
            conn.close()
        _initialised.add(path)
    return path


def _get_memory_conn() -> sqlite3.Connection:
    global _memory_conn
    with _lock:
        if _memory_conn is None:
            _memory_conn = _new_connection(MEMORY)
            _apply_schema(_memory_conn)
            _memory_conn.commit()
        return _memory_conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    """Yield a connection; commit on success, roll back on error."""
    path = get_db_path()
    if path == MEMORY:
        with _lock:  # one shared connection => serialise access
            conn = _get_memory_conn()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return

    if path not in _initialised or not Path(path).exists():
        init_db(path)
    conn = _new_connection(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------


def _user(row: Optional[sqlite3.Row]) -> Optional[UserRecord]:
    if row is None:
        return None
    return UserRecord(id=row["id"], username=row["username"], token=row["token"])


def register_user(username: str, password_hash: str,
                  token: Optional[str] = None) -> UserRecord:
    """Insert a user.  Raises ``DuplicateUserError`` if the name is taken.

    ``password_hash`` must already be a bcrypt hash (see authentication.py).
    """
    with connection() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, token) VALUES (?, ?, ?)",
                (username, password_hash, token),
            )
        except sqlite3.IntegrityError as exc:
            if "users.username" in str(exc):
                raise DuplicateUserError(username) from exc
            raise
        return UserRecord(id=cur.lastrowid, username=username, token=token)


def get_user_by_username(username: str) -> Optional[UserRecord]:
    with connection() as conn:
        row = conn.execute(
            "SELECT id, username, token FROM users WHERE username = ?", (username,)
        ).fetchone()
    return _user(row)


def get_user_by_id(user_id: int) -> Optional[UserRecord]:
    with connection() as conn:
        row = conn.execute(
            "SELECT id, username, token FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return _user(row)


def get_password_hash(username: str) -> Optional[str]:
    """Internal: used only by authentication.py to verify a login."""
    with connection() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
    return row["password_hash"] if row else None


def set_token(user_id: int, token: str) -> None:
    with connection() as conn:
        conn.execute("UPDATE users SET token = ? WHERE id = ?", (token, user_id))


def validate_token(token: Optional[str]) -> Optional[UserRecord]:
    """Return the user owning ``token`` or ``None``.  Used by M1 for the WebSocket
    handshake (``?token=``) and by the REST ``Authorization: Bearer`` check."""
    if not token or not isinstance(token, str):
        return None
    with connection() as conn:
        row = conn.execute(
            "SELECT id, username, token FROM users WHERE token = ?", (token,)
        ).fetchone()
    return _user(row)


def list_users() -> list[UserRecord]:
    """All users (token omitted) ordered by username."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, username FROM users ORDER BY username"
        ).fetchall()
    return [UserRecord(id=r["id"], username=r["username"]) for r in rows]


def instance_id():
    with connection() as conn:
        return conn.execute("SELECT value FROM database_identity WHERE id=1").fetchone()[0]
