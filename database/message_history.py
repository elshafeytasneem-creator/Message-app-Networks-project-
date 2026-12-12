"""Message persistence: store, history, and offline-sync queries.

Owner: M4.

Dedupe: ``messages.msg_id`` is UNIQUE.  ``store_message`` turns the resulting
constraint violation into an ``ExistingRecord`` carrying the original ``seq``,
so a retransmitted message is acknowledged again but never stored twice.
"""
from __future__ import annotations

import sqlite3
from typing import Optional

from database.database import (
    ExistingRecord,
    MessageRecord,
    UnknownGroupError,
    UnknownUserError,
    connection,
    utc_now_iso,
)

# Common projection: resolves sender/recipient usernames for the codecs.
_SELECT = """
SELECT m.seq, m.msg_id, m.sender_id, m.recipient_id, m.group_id,
       m.payload, m.created_at,
       su.username AS sender, ru.username AS recipient
FROM messages m
JOIN users su ON su.id = m.sender_id
LEFT JOIN users ru ON ru.id = m.recipient_id
"""


def _record(row: sqlite3.Row, cls=MessageRecord) -> MessageRecord:
    return cls(
        seq=row["seq"],
        msg_id=row["msg_id"],
        sender_id=row["sender_id"],
        recipient_id=row["recipient_id"],
        group_id=row["group_id"],
        payload=row["payload"],
        created_at=row["created_at"],
        sender=row["sender"],
        recipient=row["recipient"],
    )


def store_message(
    msg_id: str,
    sender_id: int,
    recipient_id: Optional[int],
    group_id: Optional[int],
    payload: str,
    created_at: Optional[str] = None,
) -> MessageRecord:
    """Insert a message and return it (with its DB-assigned ``seq``).

    * Exactly one of ``recipient_id`` / ``group_id`` must be set (``ValueError``).
    * If ``msg_id`` already exists, nothing is inserted and an ``ExistingRecord``
      holding the ORIGINAL row is returned.
    * Membership checks (is the sender in the group?) are the router's job; use
      ``groups.is_member``.
    """
    if (recipient_id is None) == (group_id is None):
        raise ValueError("exactly one of recipient_id or group_id must be set")
    created_at = created_at or utc_now_iso()

    with connection() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO messages (msg_id, sender_id, recipient_id, group_id,"
                " payload, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (msg_id, sender_id, recipient_id, group_id, payload, created_at),
            )
        except sqlite3.IntegrityError as exc:
            if "messages.msg_id" not in str(exc):
                raise  # FK / CHECK failure: a genuine error, not a retransmission
            row = conn.execute(_SELECT + " WHERE m.msg_id = ?", (msg_id,)).fetchone()
            return _record(row, ExistingRecord)
        row = conn.execute(_SELECT + " WHERE m.seq = ?", (cur.lastrowid,)).fetchone()
        return _record(row)


def get_message_by_msg_id(msg_id: str) -> Optional[MessageRecord]:
    with connection() as conn:
        row = conn.execute(_SELECT + " WHERE m.msg_id = ?", (msg_id,)).fetchone()
    return _record(row) if row else None


def get_history(user_id: int, with_username: str,
                limit: Optional[int] = None) -> list[MessageRecord]:
    """Private conversation between ``user_id`` and ``with_username``,
    oldest first.  ``limit`` keeps only the newest N.  Group messages are
    excluded.  Raises ``UnknownUserError`` if ``with_username`` does not exist.
    """
    with connection() as conn:
        other = conn.execute(
            "SELECT id FROM users WHERE username = ?", (with_username,)
        ).fetchone()
        if other is None:
            raise UnknownUserError(with_username)
        other_id = other["id"]
        where = (" WHERE m.group_id IS NULL AND ((m.sender_id = ? AND m.recipient_id = ?)"
                 " OR (m.sender_id = ? AND m.recipient_id = ?))")
        params: list = [user_id, other_id, other_id, user_id]
        if limit is not None:
            sql = ("SELECT * FROM (" + _SELECT + where +
                   " ORDER BY m.seq DESC LIMIT ?) ORDER BY seq ASC")
            params.append(int(limit))
        else:
            sql = _SELECT + where + " ORDER BY m.seq ASC"
        rows = conn.execute(sql, params).fetchall()
    return [_record(r) for r in rows]


def get_group_history(group_id: int,
                      limit: Optional[int] = None) -> list[MessageRecord]:
    """All messages of a group, oldest first.  Raises ``UnknownGroupError``."""
    with connection() as conn:
        if conn.execute("SELECT 1 FROM groups WHERE id = ?", (group_id,)).fetchone() is None:
            raise UnknownGroupError(group_id)
        where = " WHERE m.group_id = ?"
        params: list = [group_id]
        if limit is not None:
            sql = ("SELECT * FROM (" + _SELECT + where +
                   " ORDER BY m.seq DESC LIMIT ?) ORDER BY seq ASC")
            params.append(int(limit))
        else:
            sql = _SELECT + where + " ORDER BY m.seq ASC"
        rows = conn.execute(sql, params).fetchall()
    return [_record(r) for r in rows]


def get_messages_after(
    user_id: int, last_seen_seq: int, limit: Optional[int] = None
) -> list[MessageRecord]:
    """Offline sync: everything ``user_id`` should have with ``seq > last_seen_seq``.

    Includes messages the user sent, private messages addressed to them, and
    messages of every group they belong to.  Ascending ``seq`` (the order the
    ``sync_batch`` must use). ``limit`` bounds one sync page when supplied.
    Based only on the DB, never on socket history.
    """
    last_seen_seq = max(0, int(last_seen_seq))
    sql = _SELECT + """
    WHERE m.seq > ?
      AND (
           (m.group_id IS NULL AND (m.sender_id = ? OR m.recipient_id = ?))
           OR (m.group_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM group_members gm
                WHERE gm.group_id = m.group_id AND gm.user_id = ?))
      )
    """
    sql += " ORDER BY m.seq ASC"
    params = [last_seen_seq, user_id, user_id, user_id]
    if limit is not None:
        limit = int(limit)
        if limit < 0:
            raise ValueError("limit must be non-negative")
        sql += " LIMIT ?"
        params.append(limit)
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_record(r) for r in rows]
