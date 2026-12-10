import asyncio
import json
import uuid

import pytest

from database import database, message_history
from protocols import custom_protocol
from server import message_router
from server.connections import manager

pytestmark = pytest.mark.usefixtures("server_db")


class FakeSocket:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []

    async def send_text(self, text):
        if self.fail:
            raise RuntimeError("socket send failed")
        self.sent.append(text)

    @property
    def messages(self):
        return [json.loads(frame) for frame in self.sent]


class FakeCodec:
    @staticmethod
    def encode(message):
        return json.dumps(message)


def connect(username, socket=None):
    socket = socket or FakeSocket()
    info = manager.connect(username, socket, FakeCodec())
    return info, socket


def private_message(recipient="bob", **fields):
    message = {
        "type": "msg",
        "msg_id": str(uuid.uuid4()),
        "recipient": recipient,
        "payload": "hello",
    }
    message.update(fields)
    return message


def group_message(group_id=1, **fields):
    message = {
        "type": "group_msg",
        "msg_id": str(uuid.uuid4()),
        "group_id": group_id,
        "payload": "hello group",
    }
    message.update(fields)
    return message


def test_private_delivery_sends_ack_before_delivering():
    """Proves ACK follows storage and private forwarding reaches the recipient."""
    alice_info, alice = connect("alice")
    _, bob = connect("bob")

    asyncio.run(message_router.handle_message(alice_info, private_message()))

    assert alice.messages[0]["type"] == "ack"
    assert bob.messages[0]["type"] == "msg"
    assert alice.messages[0]["seq"] == bob.messages[0]["seq"]
    assert bob.messages[0]["sender"] == "alice"


def test_duplicate_message_resends_ack_without_storing_or_forwarding():
    """Proves sequential duplicates get identical ACKs without a second delivery."""
    alice_info, alice = connect("alice")
    _, bob = connect("bob")
    message = private_message()

    asyncio.run(message_router.handle_message(alice_info, message))
    asyncio.run(message_router.handle_message(alice_info, message))

    assert len(alice.messages) == 2
    assert alice.messages[0] == alice.messages[1]
    assert len(bob.messages) == 1
    assert message_history.get_message_by_msg_id(message["msg_id"]) is not None


def test_msg_id_owned_by_another_sender_is_rejected():
    """Proves a different authenticated sender cannot claim a stored message ID."""
    alice_info, alice = connect("alice")
    bob_info, bob = connect("bob")
    message = private_message(recipient="bob")

    asyncio.run(message_router.handle_message(alice_info, message))
    asyncio.run(
        message_router.handle_message(
            bob_info,
            private_message(recipient="alice", msg_id=message["msg_id"]),
        )
    )

    assert alice.messages == [{"type": "ack", "msg_id": message["msg_id"], "seq": 1}]
    assert [item["type"] for item in bob.messages] == ["msg", "error"]
    assert bob.messages[-1]["code"] == "BAD_FORMAT"
    record = message_history.get_message_by_msg_id(message["msg_id"])
    assert record.sender == "alice"


def test_offline_recipient_receives_message_in_sync_batch():
    """Proves offline private messages are available through sync."""
    alice_info, alice = connect("alice")
    asyncio.run(message_router.handle_message(alice_info, private_message()))
    bob_info, bob = connect("bob")

    asyncio.run(
        message_router.handle_message(
            bob_info, {"type": "sync", "last_seen_seq": 0}
        )
    )

    assert alice.messages[0]["type"] == "ack"
    assert bob.messages[0]["type"] == "sync_batch"
    assert len(bob.messages[0]["messages"]) == 1
    assert bob.messages[0]["messages"][0]["recipient"] == "bob"


def test_sync_returns_only_messages_after_latest_sequence():
    """Proves sync filters records at or below last_seen_seq."""
    alice_info, _ = connect("alice")
    for _ in range(3):
        asyncio.run(message_router.handle_message(alice_info, private_message()))
    bob_info, bob = connect("bob")

    asyncio.run(
        message_router.handle_message(
            bob_info, {"type": "sync", "last_seen_seq": 2}
        )
    )

    messages = bob.messages[0]["messages"]
    assert [message["seq"] for message in messages] == [3]


def test_private_message_is_forwarded_to_other_sender_devices():
    """Proves other sender devices receive a private message, not its origin."""
    alice_info, origin = connect("alice")
    _, other_device = connect("alice")
    _, bob = connect("bob")

    asyncio.run(message_router.handle_message(alice_info, private_message()))

    assert [message["type"] for message in origin.messages] == ["ack"]
    assert other_device.messages[0]["type"] == "msg"
    assert bob.messages[0]["type"] == "msg"


def test_private_message_to_self_reaches_other_devices_once():
    """Proves a self-message reaches each other device only once."""
    alice_info, origin = connect("alice")
    _, other_device = connect("alice")

    asyncio.run(
        message_router.handle_message(
            alice_info, private_message(recipient="alice")
        )
    )

    assert [message["type"] for message in origin.messages] == ["ack"]
    assert [message["type"] for message in other_device.messages] == ["msg"]


def test_client_spoofed_sender_is_replaced_with_connection_identity():
    """Proves the authenticated connection supplies the forwarded sender."""
    alice_info, origin = connect("alice")
    _, bob = connect("bob")

    asyncio.run(
        message_router.handle_message(
            alice_info, private_message(sender="bob")
        )
    )

    assert origin.messages[0]["type"] == "ack"
    assert bob.messages[0]["sender"] == "alice"


def test_group_message_fans_out_and_non_member_is_rejected():
    """Proves group members receive messages and a non-member is rejected."""
    alice_info, alice = connect("alice")
    _, bob = connect("bob")
    _, carol = connect("carol")
    dave_info, dave = connect("dave")

    asyncio.run(message_router.handle_message(alice_info, group_message()))
    asyncio.run(message_router.handle_message(dave_info, group_message()))

    assert alice.messages[0]["type"] == "ack"
    assert bob.messages[0]["type"] == "group_msg"
    assert carol.messages[0]["type"] == "group_msg"
    assert dave.messages[0]["code"] == "NOT_IN_GROUP"
    assert message_history.get_message_by_msg_id(
        alice.messages[0]["msg_id"]
    ) is not None


def test_failed_recipient_socket_does_not_block_other_deliveries():
    """Proves one failing recipient socket does not block successful sockets."""
    alice_info, _ = connect("alice")
    _, alice_other = connect("alice")
    _, failing_bob = connect("bob", FakeSocket(fail=True))
    _, working_bob = connect("bob")

    asyncio.run(message_router.handle_message(alice_info, private_message()))

    assert manager.count() == 3
    assert alice_other.messages[0]["type"] == "msg"
    assert working_bob.messages[0]["type"] == "msg"
    assert failing_bob.sent == []


@pytest.mark.parametrize(
    "message",
    [
        None,
        {"type": "missing"},
        {"type": "msg", "msg_id": "not-a-uuid", "recipient": "bob", "payload": "x"},
        {"type": "msg", "msg_id": str(uuid.uuid4()), "payload": "x"},
        {
            "type": "msg",
            "msg_id": str(uuid.uuid4()),
            "recipient": "bob",
            "payload": " \n\t ",
        },
    ],
)
def test_bad_input_returns_bad_format_only_to_sender(message):
    """Proves malformed router inputs return BAD_FORMAT only to their sender."""
    alice_info, alice = connect("alice")
    _, another_alice = connect("alice")

    asyncio.run(message_router.handle_message(alice_info, message))

    assert alice.messages[0]["code"] == "BAD_FORMAT"
    assert another_alice.messages == []


def test_unknown_recipient_returns_unknown_user():
    """Proves an unknown private recipient is rejected."""
    alice_info, alice = connect("alice")

    asyncio.run(
        message_router.handle_message(
            alice_info, private_message(recipient="missing-user")
        )
    )

    assert alice.messages[0]["code"] == "UNKNOWN_USER"


def test_ping_receives_pong():
    """Proves the router answers a keepalive ping."""
    alice_info, alice = connect("alice")

    asyncio.run(message_router.handle_message(alice_info, {"type": "ping"}))

    assert alice.messages == [{"type": "pong"}]


def test_dedupe_cache_evicts_oldest_entry(monkeypatch):
    """Proves the bounded duplicate cache evicts its oldest key."""
    monkeypatch.setattr(message_router.config, "DEDUPE_CACHE_SIZE", 2)
    alice_info, alice = connect("alice")
    _, bob = connect("bob")
    messages = [private_message() for _ in range(3)]

    for message in messages:
        asyncio.run(message_router.handle_message(alice_info, message))

    assert list(message_router._dedupe_cache) == [
        messages[1]["msg_id"],
        messages[2]["msg_id"],
    ]
    asyncio.run(message_router.handle_message(alice_info, messages[0]))

    assert len(bob.messages) == 3
    assert alice.messages[-1]["seq"] == 1
    assert all(
        message_history.get_message_by_msg_id(message["msg_id"]) is not None
        for message in messages
    )


def test_duplicate_is_checked_against_store_after_cache_eviction():
    """Proves storage still deduplicates after the in-memory cache evicts an ID."""
    alice_info, alice = connect("alice")
    _, bob = connect("bob")
    message = private_message()

    asyncio.run(message_router.handle_message(alice_info, message))
    message_router._dedupe_cache.clear()
    asyncio.run(message_router.handle_message(alice_info, message))

    assert len(alice.messages) == 2
    assert alice.messages[0] == alice.messages[1]
    assert len(bob.messages) == 1
    assert message_history.get_message_by_msg_id(message["msg_id"]) is not None


def test_sync_batch_maps_schema_records_to_wire_shape_in_sequence_order():
    """Proves sync maps schema records to ordered protocol message envelopes."""
    alice_info, _ = connect("alice")
    asyncio.run(
        message_router.handle_message(alice_info, private_message(recipient="bob"))
    )
    asyncio.run(
        message_router.handle_message(alice_info, group_message(group_id=1))
    )
    bob_info, bob = connect("bob")

    asyncio.run(
        message_router.handle_message(
            bob_info, {"type": "sync", "last_seen_seq": 0}
        )
    )

    messages = bob.messages[0]["messages"]
    assert [message["seq"] for message in messages] == [1, 2]
    assert messages[0]["sender"] == "alice"
    assert messages[0]["recipient"] == "bob"
    assert messages[1]["type"] == "group_msg"


def test_sync_batch_is_capped_and_indicates_continuation():
    """Proves sync returns 200 records, then the remaining record by cursor."""
    alice = database.get_user_by_username("alice")
    bob = database.get_user_by_username("bob")
    for index in range(201):
        message_history.store_message(
            str(uuid.uuid4()), alice.id, bob.id, None, f"message-{index}"
        )
    bob_info, bob_socket = connect("bob")

    asyncio.run(
        message_router.handle_message(
            bob_info, {"type": "sync", "last_seen_seq": 0}
        )
    )
    first_batch = bob_socket.messages[0]
    assert len(first_batch["messages"]) == 200
    assert first_batch["has_more"] is True
    last_seq = first_batch["messages"][-1]["seq"]

    asyncio.run(
        message_router.handle_message(
            bob_info, {"type": "sync", "last_seen_seq": last_seq}
        )
    )
    second_batch = bob_socket.messages[1]
    assert len(second_batch["messages"]) == 1
    assert second_batch["messages"][0]["seq"] == 201
    assert second_batch["has_more"] is False


def test_stored_message_record_uses_schema_column_names():
    """Proves stored message fields match the database schema."""
    alice_info, _ = connect("alice")
    message = private_message()
    asyncio.run(message_router.handle_message(alice_info, message))

    record = message_history.get_message_by_msg_id(message["msg_id"])
    assert record.sender == "alice"
    assert record.recipient == "bob"
    user = database.get_user_by_username("alice")
    assert user.token == "alice-token"
    assert not hasattr(user, "password_hash")


def test_custom_codec_round_trip_and_malformed_input():
    """Proves custom frames round-trip and malformed fields return BAD_FORMAT."""
    envelope = {
        "type": "msg",
        "msg_id": str(uuid.uuid4()),
        "seq": 1,
        "sender": "alice",
        "recipient": "bob",
        "payload": "hello|x=y\n",
        "created_at": "2026-12-07T10:00:00Z",
    }

    encoded = custom_protocol.encode_custom(envelope)

    assert custom_protocol.decode_text(encoded, "server_to_client") == envelope
    assert custom_protocol.decode_text(
        "C1|ping|unknown=x", "client_to_server"
    ) == "BAD_FORMAT"
