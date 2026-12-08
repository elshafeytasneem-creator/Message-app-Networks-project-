"""Shared envelope validation and field ordering for the wire codecs."""

import re
from typing import Any


BAD_FORMAT = "BAD_FORMAT"
MAX_FRAME = 32_768

CLIENT_FIELDS = {
    "msg": {"type", "msg_id", "recipient", "payload"},
    "group_msg": {"type", "msg_id", "group_id", "payload"},
    "sync": {"type", "last_seen_seq"},
    "ping": {"type"},
    "pong": {"type"},
}
SERVER_FIELDS = {
    "msg": {
        "type", "msg_id", "seq", "sender", "recipient", "payload", "created_at"
    },
    "group_msg": {
        "type", "msg_id", "seq", "sender", "group_id", "payload", "created_at"
    },
    "ack": {"type", "msg_id", "seq"},
    "sync_batch": {"type", "messages", "has_more"},
    "ping": {"type"},
    "pong": {"type"},
    "error": {"type", "code", "detail"},
}
FIELD_ORDER = (
    "type", "msg_id", "seq", "sender", "recipient", "group_id", "payload",
    "created_at", "last_seen_seq", "messages", "has_more", "code", "detail",
)
UUID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


class ProtocolError(ValueError):
    """Raised when an envelope cannot be encoded for the selected protocol."""


def is_nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_uuid(value: Any) -> bool:
    return isinstance(value, str) and UUID_PATTERN.fullmatch(value) is not None


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and "\x00" not in value


def valid_envelope(envelope: Any, direction: str) -> bool:
    if direction not in {"client_to_server", "server_to_client"}:
        return False
    if not isinstance(envelope, dict) or not isinstance(envelope.get("type"), str):
        return False

    fields = CLIENT_FIELDS if direction == "client_to_server" else SERVER_FIELDS
    kind = envelope["type"]
    if kind not in fields or set(envelope) != fields[kind]:
        return False

    if kind in {"msg", "group_msg", "ack"} and not _is_uuid(envelope.get("msg_id")):
        return False
    if kind == "msg" or kind == "group_msg":
        if not isinstance(envelope.get("payload"), str) or "\x00" in envelope["payload"]:
            return False
        if kind == "msg" and not _nonempty_string(envelope.get("recipient")):
            return False
        if kind == "group_msg" and not is_positive_int(envelope.get("group_id")):
            return False
        if direction == "server_to_client":
            return (
                is_positive_int(envelope.get("seq"))
                and _nonempty_string(envelope.get("sender"))
                and _nonempty_string(envelope.get("created_at"))
            )
        return True
    if kind == "ack":
        return direction == "server_to_client" and is_positive_int(envelope.get("seq"))
    if kind == "sync":
        return (
            direction == "client_to_server"
            and is_nonnegative_int(envelope.get("last_seen_seq"))
        )
    if kind == "sync_batch":
        if (
            direction != "server_to_client"
            or not isinstance(envelope["messages"], list)
            or not isinstance(envelope["has_more"], bool)
            or (envelope["has_more"] and not envelope["messages"])
        ):
            return False
        previous_seq = 0
        for message in envelope["messages"]:
            if (
                not valid_envelope(message, "server_to_client")
                or message["type"] not in {"msg", "group_msg"}
                or message["seq"] <= previous_seq
            ):
                return False
            previous_seq = message["seq"]
        return True
    if kind == "error":
        return (
            direction == "server_to_client"
            and _nonempty_string(envelope.get("code"))
            and isinstance(envelope.get("detail"), str)
        )
    return kind in {"ping", "pong"}


def require_valid_envelope(envelope: Any, direction: str) -> dict[str, Any]:
    if not valid_envelope(envelope, direction):
        raise ProtocolError(BAD_FORMAT)
    return envelope


def ordered_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    ordered = {}
    for key in FIELD_ORDER:
        if key in envelope:
            if key == "messages":
                ordered[key] = [ordered_envelope(message) for message in envelope[key]]
            else:
                ordered[key] = envelope[key]
    return ordered
