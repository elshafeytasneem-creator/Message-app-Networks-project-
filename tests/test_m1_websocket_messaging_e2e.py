from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from database import message_history
from server.connections import manager
from server.server import app

pytestmark = pytest.mark.usefixtures("server_db")


@pytest.fixture(autouse=True)
def fast_heartbeat(monkeypatch):
    from server import config

    monkeypatch.setattr(config, "PING_INTERVAL", 1)
    monkeypatch.setattr(config, "PONG_TIMEOUT", 60)


def _connected_socket(stack, client, token):
    websocket = stack.enter_context(
        client.websocket_connect(f"/ws?token={token}&proto=json")
    )
    websocket.send_json({"type": "sync", "last_seen_seq": 0})
    assert _receive_json(websocket) == {
        "type": "sync_batch",
        "messages": [],
        "has_more": False,
    }
    return websocket


def _receive_json(websocket):
    while True:
        message = websocket.receive_json()
        if message.get("type") == "ping":
            websocket.send_json({"type": "pong"})
            continue
        return message


def _private_message(msg_id, recipient, payload="e2e"):
    return {
        "type": "msg",
        "msg_id": msg_id,
        "recipient": recipient,
        "payload": payload,
    }


def _receive_ack(websocket):
    while True:
        message = _receive_json(websocket)
        if message["type"] == "ack":
            return message


def test_private_messages_work_in_both_directions():
    """Proves two real WebSocket clients can exchange private messages both ways."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")

        alice_id = str(uuid.uuid4())
        alice.send_json(_private_message(alice_id, "bob", "from alice"))
        alice_ack = _receive_json(alice)
        bob_message = _receive_json(bob)
        assert alice_ack == {
            "type": "ack",
            "msg_id": alice_id,
            "seq": 1,
        }
        assert bob_message["sender"] == "alice"
        assert bob_message["payload"] == "from alice"

        bob_id = str(uuid.uuid4())
        bob.send_json(_private_message(bob_id, "alice", "from bob"))
        bob_ack = _receive_json(bob)
        alice_message = _receive_json(alice)
        assert bob_ack == {
            "type": "ack",
            "msg_id": bob_id,
            "seq": 2,
        }
        assert alice_message["sender"] == "bob"
        assert alice_message["payload"] == "from bob"

        snapshot = client.get("/stats").json()
        # Keepalive pongs may race the snapshot and count as inbound frames.
        assert snapshot["messages_received"] >= 4
        # A keepalive may race the snapshot and is counted as a sent frame.
        assert snapshot["messages_sent"] >= 6
        assert snapshot["bytes_received"] > 0
        assert snapshot["bytes_sent"] > 0


def test_private_recipient_is_resolved_and_forwarded_with_canonical_username():
    """Proves recipient casing does not prevent delivery or leak into frames."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")
        msg_id = str(uuid.uuid4())

        alice.send_json(_private_message(msg_id, "BOB"))

        assert _receive_json(alice)["type"] == "ack"
        delivered = _receive_json(bob)
        assert delivered["msg_id"] == msg_id
        assert delivered["recipient"] == "bob"


def test_twenty_websocket_connections_can_send_and_receive():
    """Proves 20 simultaneous seeded-user devices can exchange traffic."""
    client = TestClient(app)
    with ExitStack() as stack:
        tokens = [
            "alice-token" if index % 2 == 0 else "bob-token"
            for index in range(20)
        ]
        usernames = ["alice" if index % 2 == 0 else "bob" for index in range(20)]
        sockets = [
            _connected_socket(stack, client, token)
            for token in tokens
        ]
        assert manager.count() == 20

        message_ids = [str(uuid.uuid4()) for _ in sockets]
        for index, websocket in enumerate(sockets):
            recipient = "bob" if usernames[index] == "alice" else "alice"
            websocket.send_json(
                _private_message(message_ids[index], recipient, f"from-{index}")
            )

        for index, websocket in enumerate(sockets):
            received = [_receive_json(websocket) for _ in range(20)]
            acks = [message for message in received if message["type"] == "ack"]
            payloads = [message for message in received if message["type"] == "msg"]
            assert len(acks) == 1
            assert acks[0]["msg_id"] == message_ids[index]
            assert len(payloads) == 19
            assert all(message["sender"] in {"alice", "bob"} for message in payloads)


def test_concurrent_duplicate_message_id_is_stored_once():
    """Proves concurrent submissions get matching ACKs and one recipient delivery."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice_first = _connected_socket(stack, client, "alice-token")
        alice_second = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")
        msg_id = str(uuid.uuid4())
        envelope = _private_message(msg_id, "bob", "one delivery")
        barrier = Barrier(2)

        def submit(websocket):
            barrier.wait(timeout=3)
            websocket.send_json(envelope)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(submit, alice_first)
            second = executor.submit(submit, alice_second)
            first.result(timeout=5)
            second.result(timeout=5)

        first_ack = _receive_ack(alice_first)
        second_ack = _receive_ack(alice_second)
        assert first_ack == second_ack
        assert first_ack["type"] == "ack"
        assert first_ack["msg_id"] == msg_id
        assert message_history.get_message_by_msg_id(msg_id) is not None

        bob.send_json({"type": "ping"})
        delivered = []
        while True:
            message = _receive_json(bob)
            if message["type"] == "pong":
                break
            delivered.append(message)
        assert len(delivered) == 1
        assert delivered[0]["msg_id"] == msg_id


def test_offline_recipient_receives_message_after_sync():
    """Proves an offline message is returned to the recipient on reconnect sync."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        msg_id = str(uuid.uuid4())
        alice.send_json(_private_message(msg_id, "bob", "offline"))
        assert _receive_json(alice)["type"] == "ack"

        bob = stack.enter_context(
            client.websocket_connect("/ws?token=bob-token&proto=json")
        )
        bob.send_json({"type": "sync", "last_seen_seq": 0})
        batch = _receive_json(bob)

        assert batch["type"] == "sync_batch"
        assert len(batch["messages"]) == 1
        assert batch["messages"][0]["msg_id"] == msg_id
        assert batch["messages"][0]["recipient"] == "bob"


def test_sync_filters_orders_and_returns_empty_when_current():
    """Proves sync returns only later messages in order, then an empty current batch."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")

        for index in range(3):
            msg_id = str(uuid.uuid4())
            alice.send_json(_private_message(msg_id, "bob", str(index)))
            _receive_json(alice)
            _receive_json(bob)

        bob.send_json({"type": "sync", "last_seen_seq": 1})
        later = _receive_json(bob)["messages"]
        assert [message["seq"] for message in later] == [2, 3]

        bob.send_json({"type": "sync", "last_seen_seq": 3})
        assert _receive_json(bob) == {
            "type": "sync_batch",
            "messages": [],
            "has_more": False,
        }


def test_abnormal_disconnect_does_not_disturb_other_clients():
    """Proves a disconnected socket is forgotten while another client stays usable."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")

        alice.close(code=1011)
        with pytest.raises(WebSocketDisconnect):
            alice.receive_text()
        assert manager.count() == 1
        assert manager.get_connections("alice") == []

        bob.send_json({"type": "ping"})
        assert _receive_json(bob) == {"type": "pong"}


def test_unknown_non_object_and_missing_fields_are_rejected():
    """Proves invalid decoded frame shapes return errors without ending the session."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")

        for frame in (
            '{"type":"unknown"}',
            "[]",
            '{"type":"msg"}',
        ):
            alice.send_text(frame)
            assert _receive_json(alice)["code"] == "BAD_FORMAT"

        alice.send_json({"type": "ping"})
        assert _receive_json(alice) == {"type": "pong"}


def test_group_fanout_and_nonmember_rejection_over_websockets():
    """Proves group members receive messages and a non-member is rejected end to end."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")
        carol = _connected_socket(stack, client, "carol-token")
        dave = _connected_socket(stack, client, "dave-token")

        msg_id = str(uuid.uuid4())
        alice.send_json(
            {
                "type": "group_msg",
                "msg_id": msg_id,
                "group_id": 1,
                "payload": "team",
            }
        )
        assert _receive_json(alice)["type"] == "ack"
        assert _receive_json(bob)["msg_id"] == msg_id
        assert _receive_json(carol)["msg_id"] == msg_id

        dave.send_json(
            {
                "type": "group_msg",
                "msg_id": str(uuid.uuid4()),
                "group_id": 1,
                "payload": "not allowed",
            }
        )
        assert _receive_json(dave)["code"] == "NOT_IN_GROUP"


def test_group_message_to_unknown_group_returns_group_not_found():
    """Proves an unknown group is distinct from an existing non-member group."""
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connected_socket(stack, client, "alice-token")
        alice.send_json(
            {
                "type": "group_msg",
                "msg_id": str(uuid.uuid4()),
                "group_id": 999,
                "payload": "unknown group",
            }
        )

        assert _receive_json(alice)["code"] == "GROUP_NOT_FOUND"


def test_two_devices_receive_forward_without_origin_echo():
    """Proves a second device receives a message while the origin gets only its ACK."""
    client = TestClient(app)
    with ExitStack() as stack:
        origin = _connected_socket(stack, client, "alice-token")
        other_device = _connected_socket(stack, client, "alice-token")
        bob = _connected_socket(stack, client, "bob-token")
        msg_id = str(uuid.uuid4())

        origin.send_json(_private_message(msg_id, "bob"))
        assert _receive_json(origin)["type"] == "ack"
        assert _receive_json(other_device)["msg_id"] == msg_id
        assert _receive_json(bob)["msg_id"] == msg_id

        origin.send_json({"type": "ping"})
        assert _receive_json(origin) == {"type": "pong"}
