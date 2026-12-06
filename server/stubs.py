"""TEMPORARY adapters for Task 4; replace with database and protocol modules."""

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UserRecord:
    id: int
    username: str


class StoreResult(int):
    """Integer sequence result with a flag for database-level duplicates."""

    def __new__(cls, seq: int, was_existing: bool = False):
        result = int.__new__(cls, seq)
        result.was_existing = was_existing
        return result


_users_by_username: dict[str, UserRecord] = {}
_users_by_id: dict[int, UserRecord] = {}
_messages_by_id: dict[str, dict[str, Any]] = {}
_next_seq = 1
_group_members: dict[int, list[int]] = {}


def reset_stub_data() -> None:
    """Reset temporary in-memory data for isolated tests."""
    global _next_seq
    _users_by_username.clear()
    _users_by_id.clear()
    _messages_by_id.clear()
    _group_members.clear()
    _next_seq = 1
    for username in ("alice", "bob", "carol", "dave"):
        register_stub_user(username)
    _group_members[1] = [1, 2, 3]
    _group_members[2] = [2, 3]


def register_stub_user(username: str) -> UserRecord:
    """Add a temporary user record for tests and return it."""
    existing = _users_by_username.get(username)
    if existing is not None:
        return existing
    record = UserRecord(len(_users_by_username) + 1, username)
    _users_by_username[username] = record
    _users_by_id[record.id] = record
    return record


def validate_token(token: str | None) -> str | None:
    """TEMPORARY token validation until database authentication is available."""
    if not token or not token.endswith("-token"):
        return None

    username = token[:-6]
    return username or None


class JsonCodec:
    """TEMPORARY JSON codec matching the endpoint's encode/decode interface."""

    @staticmethod
    def encode(message: dict[str, Any]) -> str:
        return json.dumps(message, separators=(",", ":"))

    @staticmethod
    def decode(frame: str) -> dict[str, Any]:
        message = json.loads(frame)
        if not isinstance(message, dict):
            raise ValueError("A WebSocket frame must contain a JSON object")
        return message


_json_codec = JsonCodec()


def get_codec(proto: str | None) -> JsonCodec | None:
    """TEMPORARY: support JSON until the Protocol B codec is available."""
    return _json_codec if proto == "json" else None


def get_user_by_username(username: str) -> UserRecord | None:
    return _users_by_username.get(username)


def get_group_members(group_id: int) -> list[int]:
    return list(_group_members.get(group_id, []))


def store_message(
    msg_id: str,
    sender_id: int,
    recipient_id: int | None,
    group_id: int | None,
    payload: str,
    created_at: str,
) -> StoreResult:
    global _next_seq
    existing = _messages_by_id.get(msg_id)
    if existing is not None:
        return StoreResult(existing["seq"], was_existing=True)

    sender = _users_by_id[sender_id]
    message: dict[str, Any] = {
        "seq": _next_seq,
        "msg_id": msg_id,
        "sender": sender.username,
        "payload": payload,
        "created_at": created_at,
        "sender_id": sender_id,
        "recipient_id": recipient_id,
        "group_id": group_id,
    }
    if group_id is not None:
        message["type"] = "group_msg"
    else:
        message["type"] = "msg"
        message["recipient"] = _users_by_id[recipient_id].username

    _messages_by_id[msg_id] = message
    _next_seq += 1
    return StoreResult(message["seq"])


def get_messages_after(user_id: str | int, last_seen_seq: int) -> list[dict[str, Any]]:
    if isinstance(user_id, str):
        user = get_user_by_username(user_id)
        user_id = user.id if user is not None else -1

    results = []
    for message in sorted(_messages_by_id.values(), key=lambda item: item["seq"]):
        if message["seq"] <= last_seen_seq:
            continue
        is_member = message["group_id"] is not None and user_id in get_group_members(
            message["group_id"]
        )
        if (
            message["sender_id"] == user_id
            or message["recipient_id"] == user_id
            or is_member
        ):
            results.append(
                {
                    key: value
                    for key, value in message.items()
                    if key not in {"sender_id", "recipient_id"}
                }
            )
    return results


reset_stub_data()
