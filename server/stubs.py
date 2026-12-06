"""TEMPORARY adapters for Task 4; replace with database and protocol modules."""

import json
from typing import Any

from .connections import manager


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


async def handle_message(info: Any, message: dict[str, Any]) -> None:
    """TEMPORARY echo handler until Task 5 adds message routing."""
    await manager.send_to_user(info.username, message)
