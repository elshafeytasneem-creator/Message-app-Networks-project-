"""Adapters from the WebSocket server to the real database and protocol modules."""

import inspect
import logging
from typing import Any, Callable

from database import authentication, database, groups, message_history
from protocols import custom_protocol, json_protocol
from starlette.concurrency import run_in_threadpool
from .stats import on_receive as _record_received
from .stats import on_send as _record_sent
from .stats import snapshot

logger = logging.getLogger(__name__)

create_group = groups.create_group
get_existing_message = message_history.get_message_by_msg_id
get_group = groups.get_group
get_group_members = groups.get_group_members
get_history = message_history.get_history
get_messages_after = message_history.get_messages_after
get_user_by_id = database.get_user_by_id
get_user_by_username = database.get_user_by_username
join_group = groups.join_group
register_user = authentication.register
store_message = message_history.store_message
validate_token = database.validate_token
verify_login = authentication.verify_login


async def call_maybe_async(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run sync seams off-loop and await async implementations directly."""
    if inspect.iscoroutinefunction(function):
        return await function(*args, **kwargs)
    result = await run_in_threadpool(function, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def track_sent(byte_count: int, message_count: int = 0) -> None:
    try:
        _record_sent(byte_count)
    except Exception:
        logger.exception("Could not record sent traffic")


def track_received(byte_count: int = 0, message_count: int = 0) -> None:
    try:
        _record_received(byte_count)
    except Exception:
        logger.exception("Could not record received traffic")


class CodecAdapter:
    """Expose the selected M3 codec through the connection manager interface."""

    def __init__(self, proto: str) -> None:
        self.proto = proto
        self.module = json_protocol if proto == "json" else custom_protocol

    async def encode(self, envelope: dict[str, Any]) -> str:
        encoder = self.module.encode_json if self.proto == "json" else self.module.encode_custom
        return await call_maybe_async(encoder, envelope)

    async def decode(self, frame: str) -> dict[str, Any] | str:
        return await call_maybe_async(
            self.module.decode_text, frame, "client_to_server"
        )


def get_codec(proto: str | None) -> CodecAdapter | None:
    """Select the negotiated protocol codec."""
    if proto not in {"json", "custom"}:
        return None
    return CodecAdapter(proto)
