import pytest

from server import message_router, stats, stubs
from server.connections import manager


@pytest.fixture(autouse=True)
def reset_server_state():
    for username in manager.online_users():
        for info in manager.get_connections(username):
            manager.disconnect(info.websocket)
    message_router._dedupe_cache.clear()
    stubs.reset_stub_data()
    stats._reset_for_tests()
    yield
    for username in manager.online_users():
        for info in manager.get_connections(username):
            manager.disconnect(info.websocket)
    message_router._dedupe_cache.clear()
    stubs.reset_stub_data()
    stats._reset_for_tests()
