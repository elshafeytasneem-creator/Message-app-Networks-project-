from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server import config
from server.connections import manager
from server.server import app


@pytest.fixture(autouse=True)
def reset_manager():
    for username in manager.online_users():
        for info in manager.get_connections(username):
            manager.disconnect(info.websocket)
    yield
    for username in manager.online_users():
        for info in manager.get_connections(username):
            manager.disconnect(info.websocket)


def test_valid_connection_registers_and_disconnects():
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        assert manager.count() == 1
        websocket.close()

    assert manager.count() == 0


@pytest.mark.parametrize(
    ("url", "code", "close_code"),
    [
        ("/ws?token=invalid&proto=json", "UNAUTHORIZED", 4401),
        ("/ws?token=alice-token&proto=unknown", "UNKNOWN_PROTO", 4400),
    ],
)
def test_handshake_errors_are_sent_before_close(url, code, close_code):
    client = TestClient(app)

    with client.websocket_connect(url) as websocket:
        assert websocket.receive_json()["code"] == code
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_text()
        assert disconnect.value.code == close_code

    assert manager.count() == 0


def test_malformed_frame_returns_error_and_connection_remains_usable():
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        websocket.send_text("{")
        assert websocket.receive_json()["code"] == "BAD_FORMAT"

        message = {"type": "ping"}
        websocket.send_json(message)
        assert websocket.receive_json() == {"type": "pong"}
        assert manager.count() == 1


def test_two_clients_can_be_connected_at_once():
    client = TestClient(app)

    with ExitStack() as stack:
        first = stack.enter_context(
            client.websocket_connect("/ws?token=alice-token&proto=json")
        )
        second = stack.enter_context(
            client.websocket_connect("/ws?token=bob-token&proto=json")
        )
        assert manager.count() == 2

        first.close()
        with pytest.raises(WebSocketDisconnect):
            first.receive_text()
        assert manager.count() == 1
        second.close()

    assert manager.count() == 0


def test_ping_timeout_disconnects_silent_client(monkeypatch):
    monkeypatch.setattr(config, "PING_INTERVAL", 0.01)
    monkeypatch.setattr(config, "PONG_TIMEOUT", 0.02)
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        assert manager.count() == 1
        assert websocket.receive_json() == {"type": "ping"}
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_text()
        assert disconnect.value.code == 4408

    assert manager.count() == 0
