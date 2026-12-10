import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from server import dependencies, message_router, stats
from server.connections import ConnectionManager, manager
from server.server import app

pytestmark = pytest.mark.usefixtures("server_db")


class FakeSocket:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []

    async def send_text(self, text):
        if self.fail:
            raise RuntimeError("socket send failed")
        self.sent.append(text)


class FakeCodec:
    @staticmethod
    def encode(message):
        return json.dumps(message, separators=(",", ":"), ensure_ascii=False)


def test_authenticated_endpoint_connection_updates_stats_hooks():
    """Proves authenticated connect/disconnect updates M4 lifecycle counters."""
    client = TestClient(app)
    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        websocket.send_json({"type": "ping"})
        assert websocket.receive_json() == {"type": "pong"}
        snapshot = stats.snapshot()
        assert snapshot["active_connections"] == 1
        assert snapshot["connections_by_proto"]["json"] == 1

    snapshot = stats.snapshot()
    assert snapshot["active_connections"] == 0
    assert snapshot["connections_by_proto"]["json"] == 0


def test_shared_send_counts_utf8_bytes_only_after_success():
    """Proves successful encoded sends count actual UTF-8 bytes."""
    connection_manager = ConnectionManager()
    socket = FakeSocket()
    asyncio.run(
        connection_manager.send_encoded(socket, "café", message_count=2)
    )

    result = stats.snapshot()
    assert socket.sent == ["café"]
    assert result["bytes_sent"] == len("café".encode("utf-8"))
    assert result["messages_sent"] == 1


def test_failed_send_is_not_counted():
    """Proves failed socket writes do not affect sent counters."""
    connection_manager = ConnectionManager()
    socket = FakeSocket(fail=True)
    connection_manager.connect("bob", socket, FakeCodec())

    assert asyncio.run(
        connection_manager.send_to_user("bob", {"type": "msg"}, message_count=1)
    ) == 0
    result = stats.snapshot()
    assert result["bytes_sent"] == 0
    assert result["messages_sent"] == 0


def test_hook_failure_does_not_break_delivery(monkeypatch):
    """Proves a failing stats hook cannot break a successful socket write."""

    def broken_hook(byte_count, message_count=0):
        raise RuntimeError("stats unavailable")

    monkeypatch.setattr(dependencies, "_record_sent", broken_hook)
    socket = FakeSocket()

    asyncio.run(manager.send_encoded(socket, "frame", message_count=1))

    assert socket.sent == ["frame"]


def test_router_sends_are_counted_as_frames_including_duplicate_ack():
    """Proves M4 counts every encoded frame rather than app-level messages."""
    alice = FakeSocket()
    bob = FakeSocket()
    alice_info = manager.connect("alice", alice, FakeCodec())
    manager.connect("bob", bob, FakeCodec())
    message = {
        "type": "msg",
        "msg_id": str(uuid.uuid4()),
        "recipient": "bob",
        "payload": "hello",
    }

    asyncio.run(message_router.handle_message(alice_info, message))
    after_new = stats.snapshot()
    assert after_new["messages_received"] == 0
    assert after_new["messages_sent"] == 2
    assert after_new["bytes_sent"] == sum(
        len(frame.encode("utf-8")) for frame in alice.sent + bob.sent
    )

    asyncio.run(message_router.handle_message(alice_info, message))
    after_duplicate = stats.snapshot()
    assert after_duplicate["messages_received"] == 0
    assert after_duplicate["messages_sent"] == 3
    assert after_duplicate["bytes_sent"] > after_new["bytes_sent"]


def test_endpoint_counts_received_frame_bytes():
    """Proves the endpoint records received UTF-8 WebSocket frame bytes."""
    client = TestClient(app)
    frame = '{"type":"ping"}'

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        websocket.send_text(frame)
        assert websocket.receive_text() == '{"type":"pong"}'
        result = stats.snapshot()
        assert result["bytes_received"] == len(frame.encode("utf-8"))
        assert result["messages_received"] == 1
        assert result["bytes_sent"] == len('{"type":"pong"}'.encode("utf-8"))
