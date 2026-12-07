import importlib
from contextlib import ExitStack
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server import config, server as server_module, stubs
from server.connections import manager
from server.server import app


def test_valid_connection_registers_and_disconnects():
    """Proves an authenticated WebSocket is registered and cleaned up."""
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        assert manager.count() == 1
        websocket.close()

    assert manager.count() == 0


def test_token_user_connects_under_canonical_username(monkeypatch):
    """Proves token authentication does not create case-duplicate identities."""
    monkeypatch.setattr(
        server_module,
        "validate_token",
        lambda token: (
            SimpleNamespace(username="ALICE") if token == "alice-token" else None
        ),
    )
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json"):
        assert len(manager.get_connections("alice")) == 1
        assert manager.get_connections("ALICE") == []


def test_stub_seed_users_are_loaded_when_module_starts():
    """Proves stub authentication tokens are seeded during module initialization."""
    importlib.reload(stubs)

    assert stubs.validate_token("alice-token").username == "alice"
    assert stubs.validate_token("bob-token").username == "bob"


def test_stats_endpoint_matches_contract_shape(monkeypatch):
    """Proves the stats route returns only contract fields, even after extension."""
    monkeypatch.setattr(
        server_module,
        "snapshot",
        lambda: {
            "active_connections": 0,
            "messages_sent": 0,
            "messages_received": 0,
            "messages_per_second": 0.0,
            "bytes_sent": 0,
            "bytes_received": 0,
            "bytes_per_second": 0.0,
            "extension_metric": 123,
        },
    )
    response = TestClient(app).get("/stats")

    assert response.status_code == 200
    assert set(response.json()) == {
        "active_connections",
        "messages_sent",
        "messages_received",
        "messages_per_second",
        "bytes_sent",
        "bytes_received",
        "bytes_per_second",
    }


@pytest.mark.parametrize(
    ("url", "code", "close_code"),
    [
        ("/ws?token=invalid&proto=json", "UNAUTHORIZED", 1008),
        ("/ws?token=alice-token&proto=unknown", "UNKNOWN_PROTO", 1008),
        ("/ws?token=invalid&proto=unknown", "UNKNOWN_PROTO", 1008),
    ],
)
def test_handshake_errors_are_sent_before_close(url, code, close_code):
    """Proves handshake errors use the expected response and close code."""
    client = TestClient(app)

    with client.websocket_connect(url) as websocket:
        assert websocket.receive_json()["code"] == code
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_text()
        assert disconnect.value.code == close_code

    assert manager.count() == 0


def test_malformed_frame_returns_error_and_connection_remains_usable():
    """Proves malformed JSON returns an error without closing the socket."""
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        websocket.send_text("{")
        assert websocket.receive_json()["code"] == "BAD_FORMAT"

        message = {"type": "ping"}
        websocket.send_json(message)
        assert websocket.receive_json() == {"type": "pong"}
        assert manager.count() == 1


def test_custom_codec_is_selected_for_the_entire_connection():
    """Proves a custom-codec WebSocket can ping and receive a custom pong."""
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=custom") as websocket:
        websocket.send_text("C1|ping")
        assert websocket.receive_text() == "C1|pong"


def test_invalid_token_error_uses_negotiated_custom_codec():
    """Proves invalid-token errors use the negotiated codec and close code."""
    client = TestClient(app)

    with client.websocket_connect("/ws?token=invalid&proto=custom") as websocket:
        assert websocket.receive_text() == (
            "C1|error|code=UNAUTHORIZED|PAYLOAD=Invalid token"
        )
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_text()
        assert disconnect.value.code == 1008


def test_two_clients_can_be_connected_at_once():
    """Proves two endpoint clients can coexist and disconnect independently."""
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
    """Proves a silent endpoint client times out and is removed."""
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
