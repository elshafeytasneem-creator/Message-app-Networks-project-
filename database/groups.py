"""Group chat storage: groups and their members.

Owner: M4.
"""
from __future__ import annotations

import sqlite3
from typing import Optional

from database.database import GroupRecord, connection


def create_group(name: str, creator_id: Optional[int] = None) -> GroupRecord:
    """Create a group; the creator (if given) is added as its first member."""
    with connection() as conn:
        cur = conn.execute("INSERT INTO groups (name) VALUES (?)", (name,))
        group_id = cur.lastrowid
        if creator_id is not None:
            conn.execute(
                "INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
                (group_id, creator_id),
            )
        return GroupRecord(id=group_id, name=name)


def get_group(group_id: int) -> Optional[GroupRecord]:
    with connection() as conn:
        row = conn.execute(
            "SELECT id, name FROM groups WHERE id = ?", (group_id,)
        ).fetchone()
    return GroupRecord(id=row["id"], name=row["name"]) if row else None


def join_group(group_id: int, user_id: int) -> bool:
    """Add a member.  Idempotent.  ``False`` if the group or user doesn't exist."""
    with connection() as conn:
        if conn.execute("SELECT 1 FROM groups WHERE id = ?", (group_id,)).fetchone() is None:
            return False
        try:
            conn.execute(
                "INSERT OR IGNORE INTO group_members (group_id, user_id) VALUES (?, ?)",
                (group_id, user_id),
            )
        except sqlite3.IntegrityError:  # unknown user_id (foreign key)
            return False
    return True


def get_group_members(group_id: int) -> list[int]:
    """User ids of every member (what the router fans a group message out to)."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT user_id FROM group_members WHERE group_id = ? ORDER BY user_id",
            (group_id,),
        ).fetchall()
    return [r["user_id"] for r in rows]


def get_group_member_names(group_id: int) -> list[str]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT u.username FROM group_members gm JOIN users u ON u.id = gm.user_id"
            " WHERE gm.group_id = ? ORDER BY u.username",
            (group_id,),
        ).fetchall()
    return [r["username"] for r in rows]


def is_member(group_id: int, user_id: int) -> bool:
    with connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
            (group_id, user_id),
        ).fetchone()
    return row is not None


def list_groups(user_id: Optional[int] = None) -> list[dict]:
    """Every group as ``{"id","name","member"}``; ``member`` is whether
    ``user_id`` already belongs to it (so the UI can offer "Join")."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT g.id, g.name,"
            " EXISTS (SELECT 1 FROM group_members gm"
            "         WHERE gm.group_id = g.id AND gm.user_id = ?) AS member"
            " FROM groups g ORDER BY g.id",
            (user_id,),
        ).fetchall()
    return [{"id": r["id"], "name": r["name"], "member": bool(r["member"])} for r in rows]
