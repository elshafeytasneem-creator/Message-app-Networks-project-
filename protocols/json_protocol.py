"""JSON text-frame codec used by the WebSocket server and browser client."""

import json
from typing import Any

from .common import (
    BAD_FORMAT,
    MAX_FRAME,
    ProtocolError,
    ordered_envelope,
    require_valid_envelope,
    valid_envelope,
)


def _encode(envelope: dict[str, Any], direction: str) -> str:
    require_valid_envelope(envelope, direction)
    frame = json.dumps(
        ordered_envelope(envelope),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    if len(frame.encode("utf-8")) > MAX_FRAME:
        raise ProtocolError(BAD_FORMAT)
    return frame


def encode_json(envelope: dict[str, Any]) -> str:
    """Encode a server-to-client envelope as a canonical JSON text frame."""
    return _encode(envelope, "server_to_client")


def encode_client(envelope: dict[str, Any]) -> str:
    """Encode a client-to-server envelope, primarily for protocol tests."""
    return _encode(envelope, "client_to_server")


def decode_text(frame: str, direction: str) -> dict[str, Any] | str:
    """Decode and validate one JSON frame for the supplied direction."""
    if not isinstance(frame, str) or len(frame.encode("utf-8")) > MAX_FRAME:
        return BAD_FORMAT
    try:
        envelope = json.loads(frame)
    except (json.JSONDecodeError, UnicodeError):
        return BAD_FORMAT
    return envelope if valid_envelope(envelope, direction) else BAD_FORMAT


def decode_client(frame: str) -> dict[str, Any] | str:
    return decode_text(frame, "client_to_server")


def decode_server(frame: str) -> dict[str, Any] | str:
    return decode_text(frame, "server_to_client")
