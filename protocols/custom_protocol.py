"""C1 escaped-pipe text-frame codec used by the WebSocket server and client."""

from typing import Any

from .common import (
    BAD_FORMAT,
    MAX_FRAME,
    ProtocolError,
    require_valid_envelope,
    valid_envelope,
)

PREFIX = "C1"
CUSTOM_FIELDS = (
    "msg_id", "seq", "sender", "recipient", "group_id", "created_at",
    "last_seen_seq", "code",
)


def _escape(value: str, payload: bool = False) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    return escaped.replace("=", "\\e") if payload else escaped


def _unescape(value: str, payload: bool = False) -> str | None:
    result = []
    escapes = {"\\": "\\", "|": "|", "n": "\n", "r": "\r"}
    if payload:
        escapes["e"] = "="
    index = 0
    while index < len(value):
        char = value[index]
        if char != "\\":
            if char == "=" and not payload:
                return None
            result.append(char)
            index += 1
            continue
        index += 1
        if index >= len(value) or value[index] not in escapes:
            return None
        result.append(escapes[value[index]])
        index += 1
    return "".join(result)


def _split_fields(frame: str) -> list[str] | None:
    fields = []
    start = 0
    index = 0
    while index < len(frame):
        if frame[index] == "\\":
            if index + 1 >= len(frame):
                return None
            index += 2
        elif frame[index] == "|":
            fields.append(frame[start:index])
            start = index + 1
            index += 1
        else:
            index += 1
    fields.append(frame[start:])
    return fields


def _encode(envelope: dict[str, Any], direction: str) -> str:
    require_valid_envelope(envelope, direction)
    kind = envelope["type"]
    parts = [PREFIX, kind]
    if kind == "sync_batch":
        messages = [_encode(item, "server_to_client") for item in envelope["messages"]]
        parts.extend(
            (
                f"count={len(messages)}",
                f"has_more={'true' if envelope['has_more'] else 'false'}",
                f"PAYLOAD={_escape(chr(10).join(messages), payload=True)}",
            )
        )
    else:
        for key in CUSTOM_FIELDS:
            if key in envelope:
                parts.append(f"{key}={_escape(str(envelope[key]))}")
        if "payload" in envelope:
            parts.append(f"PAYLOAD={_escape(envelope['payload'], payload=True)}")
        if "detail" in envelope:
            parts.append(f"PAYLOAD={_escape(envelope['detail'], payload=True)}")
    frame = "|".join(parts)
    if len(frame.encode("utf-8")) > MAX_FRAME:
        raise ProtocolError(BAD_FORMAT)
    return frame


def encode_custom(envelope: dict[str, Any]) -> str:
    """Encode a server-to-client envelope as a C1 text frame."""
    return _encode(envelope, "server_to_client")


def encode_client(envelope: dict[str, Any]) -> str:
    """Encode a client-to-server envelope, primarily for protocol tests."""
    return _encode(envelope, "client_to_server")


def _parse_integer(value: str, positive: bool = False) -> int | None:
    if not value.isascii() or not value.isdecimal():
        return None
    parsed = int(value)
    if positive and parsed == 0:
        return None
    return parsed


def _decode_one(frame: str, direction: str) -> dict[str, Any] | None:
    parts = _split_fields(frame)
    if not parts or len(parts) < 2 or parts[0] != PREFIX:
        return None
    kind = parts[1]
    if kind == "sync_batch":
        if direction != "server_to_client" or len(parts) != 5:
            return None
        if (
            not parts[2].startswith("count=")
            or not parts[3].startswith("has_more=")
            or not parts[4].startswith("PAYLOAD=")
        ):
            return None
        count = _parse_integer(parts[2][6:])
        has_more_text = parts[3][9:]
        payload = _unescape(parts[4][8:], payload=True)
        if count is None or has_more_text not in {"true", "false"} or payload is None:
            return None
        frames = payload.split("\n") if payload else []
        if len(frames) != count:
            return None
        messages = [_decode_one(item, "server_to_client") for item in frames]
        if any(message is None for message in messages):
            return None
        envelope = {
            "type": kind,
            "messages": messages,
            "has_more": has_more_text == "true",
        }
        return envelope if valid_envelope(envelope, direction) else None

    fields: dict[str, str] = {}
    payload: str | None = None
    for index, item in enumerate(parts[2:], start=2):
        if item.startswith("PAYLOAD="):
            if payload is not None or index != len(parts) - 1:
                return None
            payload = _unescape(item[8:], payload=True)
            if payload is None:
                return None
            continue
        if "=" not in item:
            return None
        key, value = item.split("=", 1)
        if key not in CUSTOM_FIELDS:
            return None
        decoded = _unescape(value)
        if decoded is None or key in fields:
            return None
        fields[key] = decoded

    envelope: dict[str, Any] = {"type": kind}
    for key in ("msg_id", "sender", "recipient", "created_at", "code"):
        if key in fields:
            envelope[key] = fields[key]
    for key in ("seq", "group_id", "last_seen_seq"):
        if key in fields:
            parsed = _parse_integer(fields[key], positive=key in {"seq", "group_id"})
            if parsed is None:
                return None
            envelope[key] = parsed
    if payload is not None:
        if kind == "error":
            envelope["detail"] = payload
        else:
            envelope["payload"] = payload
    return envelope if valid_envelope(envelope, direction) else None


def decode_text(frame: str, direction: str) -> dict[str, Any] | str:
    """Decode and validate one C1 frame for the supplied direction."""
    if (
        not isinstance(frame, str)
        or direction not in {"client_to_server", "server_to_client"}
        or len(frame.encode("utf-8")) > MAX_FRAME
        or "\r" in frame
        or "\n" in frame
    ):
        return BAD_FORMAT
    envelope = _decode_one(frame, direction)
    return envelope if envelope is not None else BAD_FORMAT


def decode_client(frame: str) -> dict[str, Any] | str:
    return decode_text(frame, "client_to_server")


def decode_server(frame: str) -> dict[str, Any] | str:
    return decode_text(frame, "server_to_client")
