"""Temporary contract-compatible stand-ins for the Phase 2 modules."""

import json
import re
import secrets
import uuid
from dataclasses import dataclass
from typing import Any, Literal


BAD_FORMAT = "BAD_FORMAT"


@dataclass(frozen=True)
class UserRecord:
    id: int
    username: str
    password_hash: str
    token: str | None


@dataclass(frozen=True)
class GroupRecord:
    id: int
    name: str


@dataclass(frozen=True)
class GroupMemberRecord:
    group_id: int
    user_id: int


@dataclass(frozen=True)
class MessageRecord:
    seq: int
    msg_id: str
    sender_id: int
    recipient_id: int | None
    group_id: int | None
    payload: str
    created_at: str


@dataclass(frozen=True)
class ExistingRecord(MessageRecord):
    pass


_users_by_username: dict[str, UserRecord] = {}
_users_by_id: dict[int, UserRecord] = {}
_groups_by_id: dict[int, GroupRecord] = {}
_group_members: dict[int, set[int]] = {}
_messages_by_id: dict[str, MessageRecord] = {}
_next_seq = 1


def reset_stub_data() -> None:
    """Reset in-memory records for isolated tests."""
    global _next_seq
    _users_by_username.clear()
    _users_by_id.clear()
    _groups_by_id.clear()
    _group_members.clear()
    _messages_by_id.clear()
    _next_seq = 1

    for username in ("alice", "bob", "carol", "dave"):
        register_stub_user(
            username,
            password_hash=_stub_password_hash(username),
            token=f"{username}-token",
        )
    group = GroupRecord(id=1, name="Team")
    _groups_by_id[group.id] = group
    _group_members[group.id] = {1, 2, 3}


def register_stub_user(
    username: str,
    password_hash: str | None = None,
    token: str | None = None,
) -> UserRecord:
    """Add a seeded user without exposing this helper as a module interface."""
    existing = _users_by_username.get(username)
    if existing is not None:
        return existing
    record = UserRecord(
        id=len(_users_by_username) + 1,
        username=username,
        password_hash=password_hash or _stub_password_hash(username),
        token=token,
    )
    _users_by_username[record.username] = record
    _users_by_id[record.id] = record
    return record


def _stub_password_hash(username: str) -> str:
    suffix = "".join(str(ord(char) % 10) for char in username)[:22].ljust(22, "a")
    return f"$2b$04${suffix}{'a' * 31}"


def register_user(
    username: str, password_hash: str
) -> UserRecord | Literal["DUPLICATE"]:
    if not isinstance(username, str) or not username or not isinstance(password_hash, str):
        return None
    if username in _users_by_username:
        return "DUPLICATE"
    return register_stub_user(
        username,
        password_hash=password_hash,
        token=secrets.token_urlsafe(32),
    )


def verify_login(
    username: str, password_hash_candidate: str
) -> UserRecord | None:
    if not isinstance(username, str) or not isinstance(password_hash_candidate, str):
        return None
    user = _users_by_username.get(username)
    if user is None or user.password_hash != password_hash_candidate:
        return None
    return user


def validate_token(token: str) -> UserRecord | None:
    if not isinstance(token, str) or not token:
        return None
    return next(
        (user for user in _users_by_id.values() if user.token == token),
        None,
    )


def get_user_by_username(username: str) -> UserRecord | None:
    if not isinstance(username, str):
        return None
    return _users_by_username.get(username)


def get_user_by_id(user_id: int) -> UserRecord | None:
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return None
    return _users_by_id.get(user_id)


def get_group_members(group_id: int) -> list[int]:
    if isinstance(group_id, bool) or not isinstance(group_id, int):
        return []
    return sorted(_group_members.get(group_id, set()))


def create_group(name: str) -> GroupRecord:
    if not isinstance(name, str) or not name:
        return None
    group_id = max(_groups_by_id, default=0) + 1
    group = GroupRecord(group_id, name)
    _groups_by_id[group_id] = group
    _group_members[group_id] = set()
    return group


def join_group(group_id: int, user_id: int) -> bool:
    if (
        isinstance(group_id, bool)
        or not isinstance(group_id, int)
        or isinstance(user_id, bool)
        or not isinstance(user_id, int)
        or group_id not in _groups_by_id
        or user_id not in _users_by_id
    ):
        return False
    _group_members[group_id].add(user_id)
    return True


def get_existing_message(msg_id: str) -> ExistingRecord | None:
    if not isinstance(msg_id, str):
        return None
    existing = _messages_by_id.get(msg_id)
    if existing is None:
        return None
    return ExistingRecord(**vars(existing))


def store_message(
    msg_id: str,
    sender_id: int,
    recipient_id: int | None,
    group_id: int | None,
    payload: str,
    created_at: str,
) -> MessageRecord | ExistingRecord:
    global _next_seq
    existing = get_existing_message(msg_id)
    if existing is not None:
        return existing

    if (
        not isinstance(msg_id, str)
        or not msg_id
        or isinstance(sender_id, bool)
        or not isinstance(sender_id, int)
        or sender_id not in _users_by_id
        or (recipient_id is not None and (
            isinstance(recipient_id, bool)
            or not isinstance(recipient_id, int)
            or recipient_id not in _users_by_id
        ))
        or (group_id is not None and (
            isinstance(group_id, bool)
            or not isinstance(group_id, int)
            or group_id not in _groups_by_id
        ))
        or ((recipient_id is None) == (group_id is None))
        or not isinstance(payload, str)
        or not isinstance(created_at, str)
        or not created_at
    ):
        return None

    record = MessageRecord(
        seq=_next_seq,
        msg_id=msg_id,
        sender_id=sender_id,
        recipient_id=recipient_id,
        group_id=group_id,
        payload=payload,
        created_at=created_at,
    )
    _messages_by_id[msg_id] = record
    _next_seq += 1
    return record


def get_messages_after(user_id: int, last_seen_seq: int) -> list[MessageRecord]:
    if (
        isinstance(user_id, bool)
        or not isinstance(user_id, int)
        or isinstance(last_seen_seq, bool)
        or not isinstance(last_seen_seq, int)
        or last_seen_seq < 0
    ):
        return []
    return [
        record
        for record in sorted(_messages_by_id.values(), key=lambda item: item.seq)
        if record.seq > last_seen_seq
        and (
            record.sender_id == user_id
            or record.recipient_id == user_id
            or (
                record.group_id is not None
                and user_id in _group_members.get(record.group_id, set())
            )
        )
    ]


def get_history(user_id: int, with_username: str) -> list[MessageRecord]:
    other_user = get_user_by_username(with_username)
    if (
        isinstance(user_id, bool)
        or not isinstance(user_id, int)
        or other_user is None
    ):
        return []
    return [
        record
        for record in sorted(_messages_by_id.values(), key=lambda item: item.seq)
        if record.group_id is None
        and (
            (record.sender_id == user_id and record.recipient_id == other_user.id)
            or (record.sender_id == other_user.id and record.recipient_id == user_id)
        )
    ]


def snapshot() -> dict[str, int | float]:
    return {
        "active_connections": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "messages_per_second": 0.0,
        "bytes_sent": 0,
        "bytes_received": 0,
        "bytes_per_second": 0.0,
    }


def _is_nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _valid_envelope(envelope: Any, direction: str) -> bool:
    if not isinstance(envelope, dict) or not isinstance(envelope.get("type"), str):
        return False
    kind = envelope["type"]
    client_fields = {
        "msg": {"type", "msg_id", "recipient", "payload"},
        "group_msg": {"type", "msg_id", "group_id", "payload"},
        "sync": {"type", "last_seen_seq"},
        "ping": {"type"},
        "pong": {"type"},
    }
    server_fields = {
        "msg": {"type", "msg_id", "seq", "sender", "recipient", "payload", "created_at"},
        "group_msg": {"type", "msg_id", "seq", "sender", "group_id", "payload", "created_at"},
        "ack": {"type", "msg_id", "seq"},
        "sync_batch": {"type", "messages"},
        "ping": {"type"},
        "pong": {"type"},
        "error": {"type", "code", "detail"},
    }
    allowed = client_fields if direction == "client_to_server" else server_fields
    fields = allowed.get(kind)
    if fields is None or set(envelope) != fields:
        return False

    if kind in {"msg", "group_msg", "ack"} and (
        not isinstance(envelope.get("msg_id"), str)
        or not _is_uuid(envelope["msg_id"])
    ):
        return False
    if kind in {"msg", "group_msg"}:
        if not isinstance(envelope.get("payload"), str) or "\x00" in envelope["payload"]:
            return False
        if direction == "server_to_client":
            if not _is_positive_int(envelope.get("seq")):
                return False
            if not _nonempty_string(envelope.get("sender")):
                return False
            if not _nonempty_string(envelope.get("created_at")):
                return False
        if kind == "msg":
            return _nonempty_string(envelope.get("recipient"))
        group_id = envelope.get("group_id")
        return isinstance(group_id, int) and not isinstance(group_id, bool) and group_id > 0
    if kind == "ack":
        return direction == "server_to_client" and _is_positive_int(envelope.get("seq"))
    if kind == "sync":
        return direction == "client_to_server" and _is_nonnegative_int(envelope.get("last_seen_seq"))
    if kind == "sync_batch":
        if direction != "server_to_client" or not isinstance(envelope.get("messages"), list):
            return False
        previous_seq = -1
        for message in envelope["messages"]:
            if (
                not isinstance(message, dict)
                or message.get("type") not in {"msg", "group_msg"}
                or not _valid_envelope(message, "server_to_client")
            ):
                return False
            seq = message.get("seq")
            if not isinstance(seq, int) or seq <= previous_seq:
                return False
            previous_seq = seq
        return True
    if kind == "error":
        return (
            direction == "server_to_client"
            and _nonempty_string(envelope.get("code"))
            and isinstance(envelope.get("detail"), str)
        )
    return kind in {"ping", "pong"}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and "\x00" not in value


def _split_custom(text: str) -> list[str]:
    fields: list[str] = []
    start = 0
    index = 0
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == "|":
            fields.append(text[start:index])
            start = index + 1
        index += 1
    fields.append(text[start:])
    return fields


def _unescape(value: str, allow_equals: bool) -> str | None:
    result: list[str] = []
    index = 0
    escapes = {"\\": "\\", "|": "|", "n": "\n", "r": "\r"}
    if allow_equals:
        escapes["e"] = "="
    while index < len(value):
        char = value[index]
        if char == "\\":
            index += 1
            if index >= len(value) or value[index] not in escapes:
                return None
            result.append(escapes[value[index]])
        else:
            result.append(char)
        index += 1
    return "".join(result)


def _decode_custom(
    text: str, direction: str
) -> dict[str, Any] | Literal["BAD_FORMAT"]:
    parts = _split_custom(text)
    if len(parts) < 2 or parts[0] != "C1" or not parts[1]:
        return BAD_FORMAT
    envelope: dict[str, Any] = {"type": parts[1]}
    seen: set[str] = set()
    for position, field in enumerate(parts[2:]):
        if "=" not in field:
            return BAD_FORMAT
        key, value = field.split("=", 1)
        if not key or key in seen:
            return BAD_FORMAT
        seen.add(key)
        is_payload = key == "PAYLOAD"
        if is_payload and position != len(parts[2:]) - 1:
            return BAD_FORMAT
        decoded = _unescape(value, allow_equals=is_payload)
        if decoded is None:
            return BAD_FORMAT
        if key in {"seq", "count", "group_id", "last_seen_seq"}:
            if not re.fullmatch(r"[0-9]+", decoded):
                return BAD_FORMAT
            envelope[key] = int(decoded)
        elif key == "PAYLOAD":
            if envelope["type"] in {"msg", "group_msg"}:
                envelope["payload"] = decoded
            elif envelope["type"] == "error":
                envelope["detail"] = decoded
            elif envelope["type"] == "sync_batch":
                count = envelope.get("count")
                if not isinstance(count, int):
                    return BAD_FORMAT
                messages = []
                if decoded:
                    for frame in decoded.split("\n"):
                        message = _decode_custom(frame, "server_to_client")
                        if message == BAD_FORMAT or not isinstance(message, dict):
                            return BAD_FORMAT
                        messages.append(message)
                if len(messages) != count:
                    return BAD_FORMAT
                envelope["messages"] = messages
            else:
                return BAD_FORMAT
        else:
            if "=" in decoded:
                return BAD_FORMAT
            envelope[key] = decoded
    return envelope if _valid_envelope(envelope, direction) else BAD_FORMAT


def decode_text(
    frame: str, direction: str
) -> dict[str, Any] | Literal["BAD_FORMAT"]:
    if not isinstance(frame, str) or direction not in {
        "client_to_server",
        "server_to_client",
    } or frame.endswith(("\n", "\r")):
        return BAD_FORMAT
    try:
        if frame.startswith("C1|"):
            return _decode_custom(frame, direction)
        envelope = json.loads(frame)
        if not _valid_envelope(envelope, direction):
            return BAD_FORMAT
        return envelope
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return BAD_FORMAT


def encode_json(envelope: dict[str, Any]) -> str:
    if not isinstance(envelope, dict):
        return BAD_FORMAT
    try:
        return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return BAD_FORMAT


def _escape_custom(value: str, allow_equals: bool) -> str:
    escaped = value.replace("\\", "\\\\").replace("|", "\\|")
    escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
    if allow_equals:
        escaped = escaped.replace("=", "\\e")
    return escaped


def encode_custom(envelope: dict[str, Any]) -> str:
    if not isinstance(envelope, dict) or not isinstance(envelope.get("type"), str):
        return BAD_FORMAT
    kind = envelope["type"]
    fields: list[tuple[str, Any]] = []
    if kind == "msg":
        fields = [(key, envelope[key]) for key in ("msg_id", "seq", "sender", "recipient", "created_at") if key in envelope]
        fields.append(("PAYLOAD", envelope.get("payload")))
    elif kind == "group_msg":
        fields = [(key, envelope[key]) for key in ("msg_id", "seq", "sender", "group_id", "created_at") if key in envelope]
        fields.append(("PAYLOAD", envelope.get("payload")))
    elif kind == "ack":
        fields = [("msg_id", envelope.get("msg_id")), ("seq", envelope.get("seq"))]
    elif kind == "sync":
        fields = [("last_seen_seq", envelope.get("last_seen_seq"))]
    elif kind == "sync_batch":
        messages = envelope.get("messages")
        if not isinstance(messages, list):
            return BAD_FORMAT
        payloads = [encode_custom(message) for message in messages]
        if any(payload == BAD_FORMAT for payload in payloads):
            return BAD_FORMAT
        fields = [("count", len(messages)), ("PAYLOAD", "\n".join(payloads))]
    elif kind == "error":
        fields = [("code", envelope.get("code")), ("PAYLOAD", envelope.get("detail"))]
    elif kind not in {"ping", "pong"}:
        return BAD_FORMAT

    frame = ["C1", kind]
    for key, value in fields:
        if key == "PAYLOAD":
            if not isinstance(value, str):
                return BAD_FORMAT
            frame.append(f"PAYLOAD={_escape_custom(value, allow_equals=True)}")
        elif key in {"seq", "count", "group_id", "last_seen_seq"}:
            valid_number = (
                _is_positive_int(value)
                if key in {"seq", "group_id"}
                else _is_nonnegative_int(value)
            )
            if not valid_number:
                return BAD_FORMAT
            frame.append(f"{key}={value}")
        elif not isinstance(value, str) or not value:
            return BAD_FORMAT
        else:
            frame.append(f"{key}={_escape_custom(value, allow_equals=False)}")
    return "|".join(frame)
