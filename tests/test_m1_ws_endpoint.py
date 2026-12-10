from contextlib import ExitStack
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from database import database
from server.api_routes import router as api_router
from server import config, server as server_module
from server.connections import manager
from server.server import app

pytestmark = pytest.mark.usefixtures("server_db")


def test_valid_connection_registers_and_disconnects():
    """Proves an authenticated WebSocket is registered and cleaned up."""
    client = TestClient(app)

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        websocket.send_json({"type": "ping"})
        assert websocket.receive_json() == {"type": "pong"}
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

    with client.websocket_connect("/ws?token=alice-token&proto=json") as websocket:
        websocket.send_json({"type": "ping"})
        assert websocket.receive_json() == {"type": "pong"}
        assert len(manager.get_connections("alice")) == 1
        assert manager.get_connections("ALICE") == []


def test_seed_users_are_available_in_the_isolated_database(server_db):
    """Proves test identities and bearer tokens come from the real database."""
    assert database.validate_token("alice-token").username == "alice"
    assert database.validate_token("bob-token").username == "bob"


def test_stats_endpoint_returns_contract_and_dashboard_fields():
    """Proves the single stats route exposes M4 counters and dashboard extras."""
    response = TestClient(app).get("/stats")

    assert response.status_code == 200
    assert {
        "active_connections",
        "messages_sent",
        "messages_received",
        "messages_per_second",
        "bytes_sent",
        "bytes_received",
        "bytes_per_second",
    }.issubset(response.json())
    assert {"peak_connections", "connections_by_proto"}.issubset(response.json())
    assert sum(route.path == "/stats" for route in api_router.routes) == 1
    assert not any(getattr(route, "path", None) == "/stats" for route in app.routes)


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
        first.send_json({"type": "ping"})
        second.send_json({"type": "ping"})
        assert first.receive_json() == {"type": "pong"}
        assert second.receive_json() == {"type": "pong"}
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
        assert websocket.receive_json() == {"type": "ping"}
        assert manager.count() == 1
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_text()
        assert disconnect.value.code == 4408

    assert manager.count() == 0
