"""REST endpoint tests (M4): auth, status codes and the contract error format."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.api_routes import router


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def reg(client, name="alice", pw="pw12"):
    r = client.post("/api/register", json={"username": name, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def hdr(token):
    return {"Authorization": f"Bearer {token}"}


def assert_error(resp, status, code):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert body["type"] == "error" and body["code"] == code and "detail" in body


# -------------------------------------------------------------- register/login
def test_register_returns_token_and_username(client):
    r = client.post("/api/register", json={"username": "Alice", "password": "pw12"})
    assert r.status_code == 200
    assert r.json()["username"] == "alice" and len(r.json()["token"]) >= 32


def test_register_duplicate_is_409_case_insensitive(client):
    reg(client, "alice")
    assert_error(client.post("/api/register", json={"username": "ALICE", "password": "pw12"}),
                 409, "DUPLICATE")


@pytest.mark.parametrize("body", [
    {}, {"username": "alice"}, {"username": "al", "password": "pw12"},
    {"username": "bad name", "password": "pw12"}, {"username": "alice", "password": "x"},
    {"username": "alice", "password": "x" * 80}, {"username": 5, "password": "pw12"},
    [1, 2],
])
def test_register_bad_format_is_400(client, body):
    assert_error(client.post("/api/register", json=body), 400, "BAD_FORMAT")


def test_register_invalid_json_is_400(client):
    r = client.post("/api/register", content=b"{nope", headers={"content-type": "application/json"})
    assert_error(r, 400, "BAD_FORMAT")


def test_login_success_wrong_password_unknown_user(client):
    token = reg(client, "alice", "right-pw")
    ok = client.post("/api/login", json={"username": "alice", "password": "right-pw"})
    assert ok.status_code == 200 and ok.json() == {"token": token, "username": "alice"}
    assert_error(client.post("/api/login", json={"username": "alice", "password": "wrong-pw"}),
                 401, "UNAUTHORIZED")
    assert_error(client.post("/api/login", json={"username": "ghost", "password": "pw12"}),
                 401, "UNAUTHORIZED")
    assert_error(client.post("/api/login", json={"username": "alice"}), 400, "BAD_FORMAT")


# ------------------------------------------------------------------- auth guard
@pytest.mark.parametrize("method,path", [
    ("get", "/api/users"), ("get", "/api/history?with=bob"), ("get", "/api/groups"),
    ("post", "/api/groups"), ("post", "/api/groups/1/join"),
])
def test_protected_endpoints_require_valid_token(client, method, path):
    assert_error(getattr(client, method)(path), 401, "UNAUTHORIZED")
    assert_error(getattr(client, method)(path, headers=hdr("bogus")), 401, "UNAUTHORIZED")
    assert_error(getattr(client, method)(path, headers={"Authorization": "Basic abc"}),
                 401, "UNAUTHORIZED")


# ------------------------------------------------------------ users and history
def test_users_lists_everyone_without_secrets(client):
    t = reg(client, "alice"); reg(client, "bob")
    r = client.get("/api/users", headers=hdr(t))
    assert r.status_code == 200
    assert [u["username"] for u in r.json()] == ["alice", "bob"]
    assert set(r.json()[0]) == {"id", "username"}


def test_history_private(client):
    import database as d
    ta, tb = reg(client, "alice"), reg(client, "bob")
    a, b = d.get_user_by_username("alice"), d.get_user_by_username("bob")
    d.store_message("m1", a.id, b.id, None, "Hello", "2026-12-04T21:57:16Z")
    r = client.get("/api/history?with=bob", headers=hdr(ta))
    assert r.status_code == 200
    assert r.json() == [{"seq": 1, "msg_id": "m1", "sender": "alice", "recipient": "bob",
                         "payload": "Hello", "created_at": "2026-12-04T21:57:16Z"}]
    assert len(client.get("/api/history?with=alice", headers=hdr(tb)).json()) == 1


def test_history_errors(client):
    t = reg(client, "alice")
    assert_error(client.get("/api/history?with=ghost", headers=hdr(t)), 404, "UNKNOWN_USER")
    assert_error(client.get("/api/history", headers=hdr(t)), 400, "BAD_FORMAT")
    assert_error(client.get("/api/history?with=a&group_id=1", headers=hdr(t)), 400, "BAD_FORMAT")
    assert_error(client.get("/api/history?with=alice&limit=0", headers=hdr(t)), 400, "BAD_FORMAT")
    assert_error(client.get("/api/history?with=alice&limit=x", headers=hdr(t)), 400, "BAD_FORMAT")


# ------------------------------------------------------------------------ groups
def test_group_create_list_join_and_history(client):
    import database as d
    ta, tb = reg(client, "alice"), reg(client, "bob")
    r = client.post("/api/groups", json={"name": "Team"}, headers=hdr(ta))
    assert r.status_code == 201
    gid = r.json()["id"]
    assert r.json() == {"id": gid, "name": "Team"}

    assert client.get("/api/groups", headers=hdr(ta)).json() == [{"id": gid, "name": "Team", "member": True}]
    assert client.get("/api/groups", headers=hdr(tb)).json() == [{"id": gid, "name": "Team", "member": False}]

    # non-member cannot read group history
    assert_error(client.get(f"/api/history?group_id={gid}", headers=hdr(tb)), 403, "NOT_IN_GROUP")

    j = client.post(f"/api/groups/{gid}/join", headers=hdr(tb))
    assert j.status_code == 200 and j.json() == {"id": gid, "name": "Team", "joined": True}
    assert client.post(f"/api/groups/{gid}/join", headers=hdr(tb)).status_code == 200  # idempotent

    a = d.get_user_by_username("alice")
    d.store_message("g1", a.id, None, gid, "hi team")
    h = client.get(f"/api/history?group_id={gid}", headers=hdr(tb)).json()
    assert h == [{"seq": 1, "msg_id": "g1", "sender": "alice", "payload": "hi team",
                  "created_at": h[0]["created_at"], "group_id": gid}]


def test_group_error_cases(client):
    t = reg(client, "alice")
    for bad in ({}, {"name": ""}, {"name": "   "}, {"name": 5}, {"name": "x" * 65}):
        assert_error(client.post("/api/groups", json=bad, headers=hdr(t)), 400, "BAD_FORMAT")
    assert_error(client.post("/api/groups/999/join", headers=hdr(t)), 404, "GROUP_NOT_FOUND")
    assert_error(client.post("/api/groups/abc/join", headers=hdr(t)), 400, "BAD_FORMAT")
    assert_error(client.get("/api/history?group_id=999", headers=hdr(t)), 404, "GROUP_NOT_FOUND")


# --------------------------------------------------------------- stats/dashboard
def test_stats_is_public_and_has_contract_fields(client):
    r = client.get("/stats")
    assert r.status_code == 200
    for key in ("active_connections", "messages_sent", "messages_received",
                "messages_per_second", "bytes_sent", "bytes_received", "bytes_per_second"):
        assert key in r.json()


def test_dashboard_served(client):
    r = client.get("/dashboard")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "/stats" in r.text


def test_unexpected_failure_is_500_in_contract_format(client, monkeypatch):
    import database as d
    monkeypatch.setattr(d, "list_users", lambda: 1 / 0)
    from server import api_routes
    monkeypatch.setattr(api_routes.db, "list_users", lambda: 1 / 0)
    t = reg(client, "alice")
    assert_error(client.get("/api/users", headers=hdr(t)), 500, "SERVER_ERROR")
