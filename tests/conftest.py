import sys
from pathlib import Path

import pytest

from server import message_router, stats
from server.connections import manager

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def reset_server_state():
    for username in manager.online_users():
        for info in manager.get_connections(username):
            manager.disconnect(info.websocket)
    message_router._dedupe_cache.clear()
    stats.reset()
    yield
    for username in manager.online_users():
        for info in manager.get_connections(username):
            manager.disconnect(info.websocket)
    message_router._dedupe_cache.clear()
    stats.reset()


@pytest.fixture
def server_db(tmp_path, monkeypatch):
    """Seed a real isolated database for WebSocket integration and router tests."""
    import database
    from database import authentication, groups

    monkeypatch.setattr(authentication, "BCRYPT_ROUNDS", 4)
    database.configure(str(tmp_path / "server-test.db"))
    database.init_db()
    users = {}
    for username in ("alice", "bob", "carol", "dave"):
        users[username] = database.register_user(
            username,
            authentication.hash_password("test-password"),
            token=f"{username}-token",
        )
    group = groups.create_group("Study Group", users["alice"].id)
    groups.join_group(group.id, users["bob"].id)
    groups.join_group(group.id, users["carol"].id)
    yield database
    database.configure(None)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Fresh database file per test; bcrypt cost lowered so tests stay fast."""
    import database
    from database import authentication

    monkeypatch.setattr(authentication, "BCRYPT_ROUNDS", 4)
    database.configure(str(tmp_path / "test.db"))
    database.init_db()
    yield database
    database.configure(None)
