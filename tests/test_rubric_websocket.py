from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from database import database, message_history
from protocols import custom_protocol, json_protocol
from server import config, message_router
from server.connections import manager
from server.server import app

pytestmark = pytest.mark.usefixtures("server_db")

CODECS = {
    "json": json_protocol,
    "custom": custom_protocol,
}


@pytest.fixture(autouse=True)
def fast_keepalives(monkeypatch):
    monkeypatch.setattr(config, "PING_INTERVAL", 1)


def _send(websocket, proto, envelope):
    codec = CODECS[proto]
    websocket.send_text(codec.encode_client(envelope))


def _receive(websocket, proto):
    codec = CODECS[proto]
    while True:
        message = codec.decode_text(websocket.receive_text(), "server_to_client")
        assert message != "BAD_FORMAT"
        if message["type"] == "ping":
            _send(websocket, proto, {"type": "pong"})
            continue
        return message


def _connect(stack, client, token, proto, last_seen_seq=0):
    websocket = stack.enter_context(
        client.websocket_connect(f"/ws?token={token}&proto={proto}")
    )
    _send(websocket, proto, {"type": "sync", "last_seen_seq": last_seen_seq})
    assert _receive(websocket, proto) == {
        "type": "sync_batch",
        "messages": [],
        "has_more": False,
    }
    return websocket


@pytest.mark.parametrize("proto", ["json", "custom"])
def test_special_character_matrix_round_trips_through_real_websockets(proto):
    client = TestClient(app)
    payloads = [
        "مرحبا بالعالم",
        'quotes: "double" and \'single\'',
        "braces: {left} {right}",
        "pipe: left|right",
        r"literal backslash: \\ and literal \n and \t",
        "real lines:\nline two\nline three",
        "emoji: 😀 🌍",
        "leading and trailing whitespace  \n  ",
        "very long: " + ("x" * 24000),
    ]

    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", proto)
        bob = _connect(stack, client, "bob-token", proto)

        for index, payload in enumerate(payloads):
            msg_id = str(uuid.uuid4())
            _send(
                alice,
                proto,
                {
                    "type": "msg",
                    "msg_id": msg_id,
                    "recipient": "bob",
                    "payload": payload,
                },
            )
            assert _receive(alice, proto) == {
                "type": "ack",
                "msg_id": msg_id,
                "seq": index + 1,
            }
            received = _receive(bob, proto)
            assert received["msg_id"] == msg_id
            assert received["payload"] == payload


@pytest.mark.parametrize(
    ("sender_proto", "recipient_proto"),
    [
        ("json", "json"),
        ("custom", "custom"),
        ("json", "custom"),
        ("custom", "json"),
    ],
)
def test_numbered_messages_have_no_gaps_or_repeats_after_reconnect(
    sender_proto, recipient_proto
):
    client = TestClient(app)
    received = []

    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", sender_proto)
        bob = _connect(stack, client, "bob-token", recipient_proto)
        for number in range(1, 6):
            msg_id = str(uuid.uuid4())
            _send(
                alice,
                sender_proto,
                {
                    "type": "msg",
                    "msg_id": msg_id,
                    "recipient": "bob",
                    "payload": str(number),
                },
            )
            assert _receive(alice, sender_proto)["type"] == "ack"
            received.append(_receive(bob, recipient_proto)["payload"])

        bob.close()
        for number in range(6, 11):
            msg_id = str(uuid.uuid4())
            _send(
                alice,
                sender_proto,
                {
                    "type": "msg",
                    "msg_id": msg_id,
                    "recipient": "bob",
                    "payload": str(number),
                },
            )
            assert _receive(alice, sender_proto)["type"] == "ack"

        bob = stack.enter_context(
            client.websocket_connect(
                f"/ws?token=bob-token&proto={recipient_proto}"
            )
        )
        _send(bob, recipient_proto, {"type": "sync", "last_seen_seq": 5})
        batch = _receive(bob, recipient_proto)
        assert batch["type"] == "sync_batch"
        assert batch["has_more"] is False
        assert [message["payload"] for message in batch["messages"]] == [
            str(number) for number in range(6, 11)
        ]
        received.extend(message["payload"] for message in batch["messages"])

        _send(bob, recipient_proto, {"type": "sync", "last_seen_seq": 10})
        assert _receive(bob, recipient_proto) == {
            "type": "sync_batch",
            "messages": [],
            "has_more": False,
        }

    assert received == [str(number) for number in range(1, 11)]


@pytest.mark.parametrize("proto", ["json", "custom"])
def test_sync_continues_across_count_and_frame_limited_pages(proto):
    alice = database.get_user_by_username("alice")
    bob = database.get_user_by_username("bob")
    assert alice is not None and bob is not None
    for index in range(205):
        message_history.store_message(
            str(uuid.uuid4()),
            alice.id,
            bob.id,
            None,
            f"page-{index}",
        )

    client = TestClient(app)
    with ExitStack() as stack:
        bob_socket = stack.enter_context(
            client.websocket_connect(f"/ws?token=bob-token&proto={proto}")
        )
        cursor = 0
        messages = []
        while True:
            _send(bob_socket, proto, {"type": "sync", "last_seen_seq": cursor})
            batch = _receive(bob_socket, proto)
            assert batch["type"] == "sync_batch"
            messages.extend(batch["messages"])
            if not batch["has_more"]:
                break
            assert 0 < len(batch["messages"]) <= 200
            cursor = batch["messages"][-1]["seq"]

    assert len(messages) == 205
    assert [message["payload"] for message in messages] == [
        f"page-{index}" for index in range(205)
    ]
    assert len({message["msg_id"] for message in messages}) == 205


def test_group_offline_sync_is_exact_once_and_excluded_from_private_history():
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", "json")
        group_ids = []
        for number in range(2):
            msg_id = str(uuid.uuid4())
            group_ids.append(msg_id)
            _send(
                alice,
                "json",
                {
                    "type": "group_msg",
                    "msg_id": msg_id,
                    "group_id": 1,
                    "payload": f"group-{number}",
                },
            )
            assert _receive(alice, "json")["type"] == "ack"

        bob = stack.enter_context(
            client.websocket_connect("/ws?token=bob-token&proto=custom")
        )
        _send(bob, "custom", {"type": "sync", "last_seen_seq": 0})
        batch = _receive(bob, "custom")
        assert [message["msg_id"] for message in batch["messages"]] == group_ids
        assert all(message["type"] == "group_msg" for message in batch["messages"])

        _send(bob, "custom", {"type": "sync", "last_seen_seq": 2})
        assert _receive(bob, "custom")["messages"] == []

        history = client.get(
            "/api/history?with=alice",
            headers={"Authorization": "Bearer bob-token"},
        )
        assert history.status_code == 200
        assert history.json() == []
        group_history = client.get(
            "/api/history?group_id=1",
            headers={"Authorization": "Bearer bob-token"},
        )
        assert [message["msg_id"] for message in group_history.json()] == group_ids


def test_simultaneous_distinct_senders_and_cross_protocol_delivery():
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", "json")
        bob = _connect(stack, client, "bob-token", "custom")
        carol = _connect(stack, client, "carol-token", "json")
        dave = _connect(stack, client, "dave-token", "custom")
        senders = [(alice, "json"), (bob, "custom"), (carol, "json")]
        envelopes = [
            {
                "type": "msg",
                "msg_id": str(uuid.uuid4()),
                "recipient": "dave",
                "payload": f"from-{index}",
            }
            for index in range(len(senders))
        ]
        barrier = Barrier(len(senders))

        def send_one(item):
            (websocket, proto), envelope = item
            barrier.wait(timeout=3)
            _send(websocket, proto, envelope)

        with ThreadPoolExecutor(max_workers=len(senders)) as executor:
            futures = [
                executor.submit(send_one, item)
                for item in zip(senders, envelopes)
            ]
            for future in futures:
                future.result(timeout=5)

        acknowledgements = [
            _receive(websocket, proto)["msg_id"]
            for websocket, proto in senders
        ]
        deliveries = [_receive(dave, "custom") for _ in senders]
        assert set(acknowledgements) == {item["msg_id"] for item in envelopes}
        assert {item["msg_id"] for item in deliveries} == set(acknowledgements)
        assert {item["payload"] for item in deliveries} == {
            "from-0",
            "from-1",
            "from-2",
        }


def test_silent_client_does_not_block_other_websocket_recipients():
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", "json")
        _connect(stack, client, "bob-token", "json")
        carol = _connect(stack, client, "carol-token", "custom")

        for recipient, proto in (("bob", "json"), ("carol", "custom")):
            msg_id = str(uuid.uuid4())
            _send(
                alice,
                "json",
                {
                    "type": "msg",
                    "msg_id": msg_id,
                    "recipient": recipient,
                    "payload": recipient,
                },
            )
            assert _receive(alice, "json")["type"] == "ack"
            if recipient == "carol":
                assert _receive(carol, proto)["payload"] == "carol"

        _send(carol, "custom", {"type": "ping"})
        assert _receive(carol, "custom") == {"type": "pong"}


def test_abrupt_disconnect_reduces_live_connection_count_within_ten_seconds():
    client = TestClient(app)
    with ExitStack() as stack:
        websocket = _connect(stack, client, "alice-token", "json")
        assert client.get("/stats").json()["active_connections"] == 1
        websocket.close(code=1011)

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if client.get("/stats").json()["active_connections"] == 0:
            break
        time.sleep(0.05)
    assert client.get("/stats").json()["active_connections"] == 0


def test_second_device_syncs_full_private_history():
    client = TestClient(app)
    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", "json")
        bob = _connect(stack, client, "bob-token", "custom")
        for sender, proto, recipient, payload in (
            (alice, "json", "bob", "first"),
            (bob, "custom", "alice", "second"),
        ):
            msg_id = str(uuid.uuid4())
            _send(
                sender,
                proto,
                {
                    "type": "msg",
                    "msg_id": msg_id,
                    "recipient": recipient,
                    "payload": payload,
                },
            )
            assert _receive(sender, proto)["type"] == "ack"
            assert _receive(bob if recipient == "bob" else alice,
                            "custom" if recipient == "bob" else "json")["msg_id"] == msg_id
        alice.close()

        login = client.post(
            "/api/login",
            json={"username": "alice", "password": "test-password"},
        )
        assert login.status_code == 200
        second_device = stack.enter_context(
            client.websocket_connect(
                f"/ws?token={login.json()['token']}&proto=custom"
            )
        )
        _send(second_device, "custom", {"type": "sync", "last_seen_seq": 0})
        history = _receive(second_device, "custom")["messages"]
        assert [message["payload"] for message in history] == ["first", "second"]


def test_concurrent_duplicate_id_from_different_senders_is_rejected(monkeypatch):
    client = TestClient(app)
    lookup_barrier = Barrier(2)
    original_lookup = message_router.get_existing_message

    def synchronized_lookup(msg_id):
        lookup_barrier.wait(timeout=3)
        return original_lookup(msg_id)

    monkeypatch.setattr(message_router, "get_existing_message", synchronized_lookup)
    with ExitStack() as stack:
        alice = _connect(stack, client, "alice-token", "json")
        bob = _connect(stack, client, "bob-token", "json")
        carol = _connect(stack, client, "carol-token", "json")
        msg_id = str(uuid.uuid4())
        messages = [
            {
                "type": "msg",
                "msg_id": msg_id,
                "recipient": "carol",
                "payload": "same identity",
            },
            {
                "type": "msg",
                "msg_id": msg_id,
                "recipient": "carol",
                "payload": "same identity",
            },
        ]
        barrier = Barrier(2)

        def submit(item):
            websocket, envelope = item
            barrier.wait(timeout=3)
            websocket.send_json(envelope)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(submit, item)
                for item in ((alice, messages[0]), (bob, messages[1]))
            ]
            for future in futures:
                future.result(timeout=5)

        responses = [_receive(alice, "json"), _receive(bob, "json")]
        assert sorted(response["type"] for response in responses) == [
            "ack",
            "error",
        ]
        error_response = next(item for item in responses if item["type"] == "error")
        assert error_response["code"] == "BAD_FORMAT"
        assert _receive(carol, "json")["msg_id"] == msg_id
        assert message_history.get_message_by_msg_id(msg_id) is not None
