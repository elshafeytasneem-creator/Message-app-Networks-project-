"""Group chat storage: groups and their members.

Owner: M4.
"""
from __future__ import annotations

import sqlite3
from typing import Optional

from database.database import GroupRecord, connection


def create_group(name: str, creator_id: Optional[int] = None, invitees: tuple[int, ...] = ()) -> GroupRecord:
    """Create a group; the creator (if given) is added as its first member."""
    with connection() as conn:
        cur = conn.execute("INSERT INTO groups (name, creator_id) VALUES (?, ?)", (name, creator_id))
        group_id = cur.lastrowid
        if creator_id is not None:
            conn.execute(
                "INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
                (group_id, creator_id),
            )
        conn.executemany("INSERT OR IGNORE INTO group_members (group_id, user_id) VALUES (?, ?)", [(group_id, uid) for uid in invitees])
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
    with connection() as conn:
        rows = conn.execute("SELECT g.id, g.name, g.creator_id FROM groups g JOIN group_members gm ON gm.group_id=g.id WHERE gm.user_id=? ORDER BY g.id", (user_id,)).fetchall()
    return [{"id": r["id"], "name": r["name"], "member": True, "is_creator": r["creator_id"] == user_id} for r in rows]


def invite_members(group_id: int, creator_id: int, invitees: tuple[int, ...]) -> bool:
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT creator_id FROM groups WHERE id=?", (group_id,)).fetchone()
        if row is None or row["creator_id"] != creator_id:
            return False
        conn.executemany("INSERT OR IGNORE INTO group_members (group_id,user_id) VALUES (?,?)", [(group_id, uid) for uid in invitees])
        return True


def leave_group(group_id: int, user_id: int) -> str:
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT g.creator_id FROM groups g JOIN group_members gm ON gm.group_id=g.id WHERE g.id=? AND gm.user_id=?", (group_id, user_id)).fetchone()
        if row is None:
            return "missing"
        conn.execute("DELETE FROM group_members WHERE group_id=? AND user_id=?", (group_id, user_id))
        successor = conn.execute("SELECT user_id FROM group_members WHERE group_id=? ORDER BY rowid LIMIT 1", (group_id,)).fetchone()
        if successor is None:
            # Retain an inaccessible empty group to preserve history and prevent ID reuse.
            conn.execute("UPDATE groups SET creator_id=NULL WHERE id=?", (group_id,))
        elif row["creator_id"] == user_id or row["creator_id"] is None:
            conn.execute("UPDATE groups SET creator_id=? WHERE id=?", (successor["user_id"], group_id))
        return "left"
