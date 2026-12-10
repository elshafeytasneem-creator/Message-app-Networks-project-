import asyncio
import time

from server import config
from server.connections import ConnectionManager


class FakeSocket:
    def __init__(self, fail=False, delay=0):
        self.fail = fail
        self.delay = delay
        self.sent = []
        self.accept_calls = 0
        self.close_codes = []

    async def accept(self):
        self.accept_calls += 1

    async def send_text(self, text):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("socket send failed")
        self.sent.append(text)

    async def close(self, code=1000):
        self.close_codes.append(code)


class FakeCodec:
    def __init__(self, prefix):
        self.prefix = prefix
        self.encoded = []

    def encode(self, message_obj):
        self.encoded.append(message_obj)
        return f"{self.prefix}:{message_obj['type']}"


def test_connect_count_online_users_and_multi_device():
    """Proves each active device is counted independently."""
    manager = ConnectionManager()
    first = FakeSocket()
    second = FakeSocket()

    first_info = manager.connect("alice", first, FakeCodec("a"))
    second_info = manager.connect("alice", second, FakeCodec("b"))

    assert first_info.websocket is first
    assert manager.count() == 2
    assert manager.online_users() == ["alice"]
    assert len(manager.get_connections("alice")) == 2
    assert manager.get_connections("alice") is not manager.get_connections("alice")
    assert first.accept_calls == second.accept_calls == 0


def test_partial_disconnect_keeps_user_online():
    """Proves disconnecting one device leaves the user's other device online."""
    manager = ConnectionManager()
    first = FakeSocket()
    second = FakeSocket()
    manager.connect("alice", first, FakeCodec("a"))
    manager.connect("alice", second, FakeCodec("b"))

    manager.disconnect(first)

    assert manager.count() == 1
    assert manager.online_users() == ["alice"]
    assert [info.websocket for info in manager.get_connections("alice")] == [second]


def test_full_disconnect_cleans_up_user_entry():
    """Proves disconnecting the last device removes the user from the manager."""
    manager = ConnectionManager()
    socket = FakeSocket()
    manager.connect("alice", socket, FakeCodec("a"))

    manager.disconnect(socket)

    assert manager.count() == 0
    assert manager.online_users() == []
    assert manager.get_connections("alice") == []


def test_double_disconnect_is_idempotent():
    """Proves repeated cleanup leaves connection state empty."""
    manager = ConnectionManager()
    socket = FakeSocket()
    manager.connect("alice", socket, FakeCodec("a"))

    manager.disconnect(socket)
    manager.disconnect(socket)

    assert manager.count() == 0
    assert manager.online_users() == []


def test_send_to_multi_device_user_sends_to_every_socket():
    """Proves manager delivery reaches every device for one user."""
    manager = ConnectionManager()
    first = FakeSocket()
    second = FakeSocket()
    manager.connect("alice", first, FakeCodec("a"))
    manager.connect("alice", second, FakeCodec("b"))

    sent = asyncio.run(manager.send_to_user("alice", {"type": "ping"}))

    assert sent == 2
    assert first.sent == ["a:ping"]
    assert second.sent == ["b:ping"]


def test_failing_socket_is_removed_without_affecting_other_sockets():
    """Proves a failed socket does not block another recipient device."""
    manager = ConnectionManager()
    failing = FakeSocket(fail=True)
    working = FakeSocket()
    manager.connect("alice", failing, FakeCodec("bad"))
    manager.connect("alice", working, FakeCodec("ok"))

    sent = asyncio.run(manager.send_to_user("alice", {"type": "ping"}))

    assert sent == 1
    assert manager.count() == 1
    assert [info.websocket for info in manager.get_connections("alice")] == [working]
    assert working.sent == ["ok:ping"]


def test_send_to_offline_user_returns_zero():
    """Proves sending to an offline user has no successful deliveries."""
    manager = ConnectionManager()

    assert asyncio.run(manager.send_to_user("alice", {"type": "ping"})) == 0


def test_each_connection_uses_its_own_codec():
    """Proves multi-device sends use each socket's negotiated codec."""
    manager = ConnectionManager()
    first_socket = FakeSocket()
    second_socket = FakeSocket()
    first_codec = FakeCodec("json")
    second_codec = FakeCodec("custom")
    message = {"type": "msg"}
    manager.connect("alice", first_socket, first_codec)
    manager.connect("alice", second_socket, second_codec)

    asyncio.run(manager.send_to_user("alice", message))

    assert first_socket.sent == ["json:msg"]
    assert second_socket.sent == ["custom:msg"]
    assert first_codec.encoded == [message]
    assert second_codec.encoded == [message]


def test_send_accepts_contract_encoder_function():
    """Proves a function-based contract encoder is supported."""
    manager = ConnectionManager()
    socket = FakeSocket()

    def encode_json(envelope):
        return f"json:{envelope['type']}"

    manager.connect("alice", socket, encode_json)

    sent = asyncio.run(manager.send_to_user("alice", {"type": "ping"}))

    assert sent == 1
    assert socket.sent == ["json:ping"]


def test_slow_socket_times_out_without_blocking_a_peer(monkeypatch):
    """Proves timed-out sockets are dropped while another device receives promptly."""
    monkeypatch.setattr(config, "SEND_TIMEOUT_SECONDS", 0.02)
    manager = ConnectionManager()
    slow = FakeSocket(delay=0.2)
    fast = FakeSocket()
    manager.connect("alice", slow, FakeCodec("slow"))
    manager.connect("alice", fast, FakeCodec("fast"))

    started = time.monotonic()
    sent = asyncio.run(manager.send_to_user("alice", {"type": "ping"}))
    elapsed = time.monotonic() - started

    assert sent == 1
    assert fast.sent == ["fast:ping"]
    assert slow.close_codes == [1011]
    assert manager.count() == 1
    assert elapsed < 0.15
