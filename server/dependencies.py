"""External module boundary for the server and its temporary Phase 2 stubs."""

import inspect
from typing import Any, Callable

from .stubs import (
    create_group,
    decode_text,
    encode_custom,
    encode_json,
    # NOT IN CONTRACT, resolve at integration: database-first dedupe lookup.
    get_existing_message,
    get_group_members,
    get_history,
    get_messages_after,
    # NOT IN CONTRACT, resolve at integration: schema rows contain IDs, not usernames.
    get_user_by_id,
    get_user_by_username,
    join_group,
    register_user,
    snapshot,
    store_message,
    validate_token,
    verify_login,
)

# Phase 2 replacements, using the modules named in api_contract.md:
# from database import (register_user, verify_login, validate_token, store_message,
#                       get_messages_after, get_history, create_group, join_group,
#                       get_group_members, get_user_by_username)
# from protocols import decode_text, encode_json, encode_custom  # M3 Python codec
# from server.stats import snapshot  # M4 stats.py; that file is not present yet


async def call_maybe_async(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call a contract function whether its implementation is sync or async."""
    result = function(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


class CodecAdapter:
    """Expose the endpoint's encode/decode shape over the M3 codec functions."""

    def __init__(self, proto: str) -> None:
        self.proto = proto

    async def encode(self, envelope: dict[str, Any]) -> str:
        encoder = encode_json if self.proto == "json" else encode_custom
        return await call_maybe_async(encoder, envelope)

    async def decode(self, frame: str) -> dict[str, Any] | str:
        if self.proto == "json" and frame.startswith("C1|"):
            return "BAD_FORMAT"
        if self.proto == "custom" and not frame.startswith("C1|"):
            return "BAD_FORMAT"
        return await call_maybe_async(decode_text, frame, "client_to_server")


def get_codec(proto: str | None) -> CodecAdapter | None:
    """NOT IN CONTRACT, resolve at integration: select the negotiated codec."""
    if proto not in {"json", "custom"}:
        return None
    return CodecAdapter(proto)
