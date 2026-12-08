import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from server import dependencies, message_router, stats, stubs
from server.connections import ConnectionManager, manager
from server.server import app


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


def test_snapshot_starts_empty_with_contract_fields():
    """Proves an empty process returns the complete stats snapshot."""
    assert stats.snapshot() == {
        "active_connections": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "messages_per_second": 0.0,
        "bytes_sent": 0,
        "bytes_received": 0,
        "bytes_per_second": 0.0,
    }


def test_snapshot_uses_live_connection_manager_count():
    """Proves active connection stats use the connection manager."""
    socket = FakeSocket()
    manager.connect("alice", socket, FakeCodec())

    assert stats.snapshot()["active_connections"] == 1


def test_rates_decay_after_the_recent_window(monkeypatch):
    """Proves rates use a recent window while cumulative totals remain."""
    now = [100.0]
    monkeypatch.setattr(stats.time, "monotonic", lambda: now[0])
    stats.record_sent(byte_count=40, message_count=2)
    stats.record_received(byte_count=10, message_count=1)

    recent = stats.snapshot()
    assert recent["messages_per_second"] == pytest.approx(0.3)
    assert recent["bytes_per_second"] == pytest.approx(5.0)

    now[0] += stats.WINDOW_SECONDS + 1
    decayed = stats.snapshot()
    assert decayed["messages_per_second"] == 0
    assert decayed["bytes_per_second"] == 0
    assert decayed["messages_sent"] == 2
    assert decayed["messages_received"] == 1
    assert decayed["bytes_sent"] == 40
    assert decayed["bytes_received"] == 10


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
    assert result["messages_sent"] == 2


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


def test_router_counts_only_newly_accepted_messages_and_encoded_sends():
    """Proves duplicates add bytes but not new message counts or deliveries."""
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
    assert after_new["messages_received"] == 1
    assert after_new["messages_sent"] == 1
    assert after_new["bytes_sent"] == sum(
        len(frame.encode("utf-8")) for frame in alice.sent + bob.sent
    )

    asyncio.run(message_router.handle_message(alice_info, message))
    after_duplicate = stats.snapshot()
    assert after_duplicate["messages_received"] == 1
    assert after_duplicate["messages_sent"] == 1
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
        assert result["messages_received"] == 0
        assert result["bytes_sent"] == len('{"type":"pong"}'.encode("utf-8"))
