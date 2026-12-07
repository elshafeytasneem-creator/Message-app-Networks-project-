"""Temporary message dispatch and delivery logic for the WebSocket server."""

import logging
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Mapping

from . import config
from .connections import ConnectionInfo, manager
from .dependencies import (
    call_maybe_async,
    get_existing_message,
    get_group,
    get_group_members,
    get_messages_after,
    get_user_by_id,
    get_user_by_username,
    store_message,
    track_received,
)


logger = logging.getLogger(__name__)
_dedupe_cache: OrderedDict[str, int] = OrderedDict()


def error(code: str, detail: str) -> dict[str, str]:
    return {"type": "error", "code": code, "detail": detail}


async def reply(
    info: ConnectionInfo, obj: dict[str, Any], message_count: int = 0
) -> None:
    """Encode and send one response to its originating connection."""
    try:
        encoded = await call_maybe_async(info.codec.encode, obj)
        await manager.send_encoded(info.websocket, encoded, message_count)
    except Exception:
        logger.exception("Could not reply to username=%s", info.username)
        manager.disconnect(info.websocket)


async def handle_message(info: ConnectionInfo, message: Any) -> None:
    """Validate and dispatch one decoded client message."""
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        await reply(info, error("BAD_FORMAT", "Expected a message object with a type"))
        return

    handlers = {
        "msg": _handle_private_message,
        "group_msg": _handle_group_message,
        "sync": _handle_sync,
        "ping": _handle_ping,
        "pong": _handle_pong,
    }
    handler = handlers.get(message["type"])
    if handler is None:
        await reply(info, error("BAD_FORMAT", "Unknown message type"))
        return
    await handler(info, message)


def _has_fields(
    message: dict[str, Any],
    required: set[str],
    allowed: set[str],
) -> bool:
    return required.issubset(message) and set(message).issubset(allowed)


def _valid_msg_id(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def _valid_payload(value: Any) -> bool:
    return isinstance(value, str)


def _record_value(record: Any, key: str) -> Any:
    if isinstance(record, Mapping):
        return record.get(key)
    return getattr(record, key, None)


def _result_seq(result: Any) -> int:
    seq = result if isinstance(result, int) else _record_value(result, "seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq <= 0:
        raise ValueError("store_message returned an invalid sequence number")
    return seq


def _is_existing_record(result: Any) -> bool:
    return bool(
        getattr(result, "was_existing", False)
        or getattr(result, "existing", False)
        or type(result).__name__ == "ExistingRecord"
    )


def _cache_seq(msg_id: str, seq: int) -> None:
    size = config.DEDUPE_CACHE_SIZE
    if size <= 0:
        _dedupe_cache.clear()
        return
    _dedupe_cache[msg_id] = seq
    while len(_dedupe_cache) > size:
        _dedupe_cache.popitem(last=False)


async def _sender_id(info: ConnectionInfo) -> int | None:
    sender = await call_maybe_async(get_user_by_username, info.username)
    user_id = _record_value(sender, "id")
    return user_id if isinstance(user_id, int) and not isinstance(user_id, bool) else None


def _created_at() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


async def _handle_private_message(
    info: ConnectionInfo, message: dict[str, Any]
) -> None:
    required = {"type", "msg_id", "recipient", "payload"}
    allowed = required | {"sender"}
    if (
        not _has_fields(message, required, allowed)
        or not _valid_msg_id(message.get("msg_id"))
        or not isinstance(message.get("recipient"), str)
        or not message["recipient"]
        or not _valid_payload(message.get("payload"))
    ):
        await reply(info, error("BAD_FORMAT", "Invalid private message fields"))
        return

    message["sender"] = info.username
    sender_id = await _sender_id(info)
    recipient = await call_maybe_async(get_user_by_username, message["recipient"])
    recipient_id = _record_value(recipient, "id")
    if sender_id is None:
        await reply(info, error("UNAUTHORIZED", "Sender is not a known user"))
        return

    msg_id = message["msg_id"]
    existing = await call_maybe_async(get_existing_message, msg_id)
    if existing is not None:
        seq = _result_seq(existing)
        _cache_seq(msg_id, seq)
        await reply(info, {"type": "ack", "msg_id": msg_id, "seq": seq})
        return

    recipient_name = _record_value(recipient, "username")
    if (
        not isinstance(recipient_id, int)
        or isinstance(recipient_id, bool)
        or not isinstance(recipient_name, str)
        or not recipient_name
    ):
        await reply(info, error("UNKNOWN_USER", "Recipient does not exist"))
        return

    created_at = _created_at()
    result = await call_maybe_async(
        store_message,
        msg_id,
        sender_id,
        recipient_id,
        None,
        message["payload"],
        created_at,
    )
    seq = _result_seq(result)
    _cache_seq(msg_id, seq)
    if not _is_existing_record(result):
        track_received(message_count=1)
    await reply(info, {"type": "ack", "msg_id": msg_id, "seq": seq})
    if _is_existing_record(result):
        return

    outgoing = {
        "type": "msg",
        "msg_id": msg_id,
        "seq": seq,
        "sender": info.username,
        "recipient": recipient_name,
        "payload": message["payload"],
        "created_at": created_at,
    }
    if recipient_name == info.username:
        await _deliver_to_other_connections(info, outgoing)
    else:
        await manager.send_to_user(
            recipient_name, outgoing, message_count=1
        )
        await _deliver_to_other_connections(info, outgoing)


async def _handle_group_message(
    info: ConnectionInfo, message: dict[str, Any]
) -> None:
    required = {"type", "msg_id", "group_id", "payload"}
    allowed = required | {"sender"}
    group_id = message.get("group_id")
    if (
        not _has_fields(message, required, allowed)
        or not _valid_msg_id(message.get("msg_id"))
        or isinstance(group_id, bool)
        or not isinstance(group_id, int)
        or group_id <= 0
        or not _valid_payload(message.get("payload"))
    ):
        await reply(info, error("BAD_FORMAT", "Invalid group message fields"))
        return

    message["sender"] = info.username
    sender_id = await _sender_id(info)
    if sender_id is None:
        await reply(info, error("UNAUTHORIZED", "Sender is not a known user"))
        return

    msg_id = message["msg_id"]
    existing = await call_maybe_async(get_existing_message, msg_id)
    if existing is not None:
        seq = _result_seq(existing)
        _cache_seq(msg_id, seq)
        await reply(info, {"type": "ack", "msg_id": msg_id, "seq": seq})
        return

    group = await call_maybe_async(get_group, group_id)
    if group is None:
        await reply(info, error("GROUP_NOT_FOUND", "Group does not exist"))
        return

    member_ids = await call_maybe_async(get_group_members, group_id)
    if sender_id not in member_ids:
        await reply(info, error("NOT_IN_GROUP", "Sender is not a member of the group"))
        return

    created_at = _created_at()
    result = await call_maybe_async(
        store_message,
        msg_id,
        sender_id,
        None,
        group_id,
        message["payload"],
        created_at,
    )
    seq = _result_seq(result)
    _cache_seq(msg_id, seq)
    if not _is_existing_record(result):
        track_received(message_count=1)
    await reply(info, {"type": "ack", "msg_id": msg_id, "seq": seq})
    if _is_existing_record(result):
        return

    outgoing = {
        "type": "group_msg",
        "msg_id": msg_id,
        "seq": seq,
        "sender": info.username,
        "group_id": group_id,
        "payload": message["payload"],
        "created_at": created_at,
    }
    online_user_ids = {}
    for username in manager.online_users():
        record = await call_maybe_async(get_user_by_username, username)
        user_id = _record_value(record, "id")
        if isinstance(user_id, int) and user_id in member_ids:
            online_user_ids[user_id] = username

    for user_id in member_ids:
        username = online_user_ids.get(user_id)
        if username is None:
            continue
        try:
            if username == info.username:
                await _deliver_to_other_connections(info, outgoing)
            else:
                await manager.send_to_user(
                    username, outgoing, message_count=1
                )
        except Exception:
            logger.exception(
                "Could not deliver group message to username=%s", username
            )
async def _deliver_to_other_connections(
    info: ConnectionInfo, message: dict[str, Any]
) -> None:
    for connection in manager.get_connections(info.username):
        if connection.websocket is info.websocket:
            continue
        try:
            encoded = await call_maybe_async(connection.codec.encode, message)
            await manager.send_encoded(
                connection.websocket, encoded, message_count=1
            )
        except Exception:
            logger.exception("Could not forward message to username=%s", info.username)
            manager.disconnect(connection.websocket)


async def _handle_sync(info: ConnectionInfo, message: dict[str, Any]) -> None:
    allowed = {"type", "last_seen_seq"}
    if set(message) != allowed:
        await reply(info, error("BAD_FORMAT", "Invalid sync fields"))
        return

    last_seen_seq = message["last_seen_seq"]
    if (
        isinstance(last_seen_seq, bool)
        or not isinstance(last_seen_seq, int)
        or last_seen_seq < 0
    ):
        await reply(info, error("BAD_FORMAT", "last_seen_seq must be a non-negative integer"))
        return

    user_id = await _sender_id(info)
    if user_id is None:
        await reply(info, error("UNAUTHORIZED", "Sender is not a known user"))
        return
    records = await call_maybe_async(get_messages_after, user_id, last_seen_seq)
    messages = []
    for record in records:
        sender_id = _record_value(record, "sender_id")
        sender = await call_maybe_async(get_user_by_id, sender_id)
        sender_name = _record_value(sender, "username")
        group_id = _record_value(record, "group_id")
        if group_id is not None:
            outgoing = {
                "type": "group_msg",
                "msg_id": _record_value(record, "msg_id"),
                "seq": _record_value(record, "seq"),
                "sender": sender_name,
                "group_id": group_id,
                "payload": _record_value(record, "payload"),
                "created_at": _record_value(record, "created_at"),
            }
        else:
            recipient = await call_maybe_async(
                get_user_by_id, _record_value(record, "recipient_id")
            )
            outgoing = {
                "type": "msg",
                "msg_id": _record_value(record, "msg_id"),
                "seq": _record_value(record, "seq"),
                "sender": sender_name,
                "recipient": _record_value(recipient, "username"),
                "payload": _record_value(record, "payload"),
                "created_at": _record_value(record, "created_at"),
            }
        messages.append(outgoing)
    await reply(
        info,
        {"type": "sync_batch", "messages": messages},
        message_count=len(messages),
    )


async def _handle_ping(info: ConnectionInfo, message: dict[str, Any]) -> None:
    if set(message) != {"type"}:
        await reply(info, error("BAD_FORMAT", "Invalid ping fields"))
        return
    await reply(info, {"type": "pong"})


async def _handle_pong(info: ConnectionInfo, message: dict[str, Any]) -> None:
    if set(message) != {"type"}:
        await reply(info, error("BAD_FORMAT", "Invalid pong fields"))
