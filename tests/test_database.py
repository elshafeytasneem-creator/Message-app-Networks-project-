"""Unit tests for the database layer (M4): schema, auth, messages, sync, groups."""
import sqlite3

import pytest

import database as d
from database import authentication as auth
from database import database as dbcore


def mk(db, name, password="pw12"):
    return auth.register(name, password)


# ---------------------------------------------------------------- schema
def test_schema_creates_tables_indexes_and_enables_foreign_keys(db):
    with dbcore.connection() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert {"users", "messages", "groups", "group_members"} <= tables
    assert {"ux_users_username", "ux_users_token", "ux_messages_msg_id",
            "ix_messages_recipient_seq", "ix_messages_group_seq"} <= indexes


def test_init_db_is_idempotent(db):
    d.init_db()
    d.init_db()


# ------------------------------------------------------------------ auth
def test_register_stores_bcrypt_hash_not_plaintext(db):
    mk(db, "alice", "secret-pw")
    with dbcore.connection() as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert stored != "secret-pw" and "secret-pw" not in stored
    assert stored.startswith("$2")  # bcrypt marker


def test_same_password_gets_different_hashes(db):
    assert auth.hash_password("same") != auth.hash_password("same")


def test_duplicate_username_rejected(db):
    mk(db, "alice")
    with pytest.raises(d.DuplicateUserError):
        mk(db, "alice")


def test_verify_login_right_and_wrong_password(db):
    mk(db, "alice", "right-pw")
    assert auth.verify_login("alice", "right-pw").username == "alice"
    assert auth.verify_login("alice", "wrong-pw") is None
    assert auth.verify_login("nobody", "x") is None


def test_token_issued_on_register_and_reused_on_login(db):
    u = mk(db, "alice", "pw12")
    assert u.token and len(u.token) >= 32
    assert auth.verify_login("alice", "pw12").token == u.token  # multi-device


def test_validate_token(db):
    u = mk(db, "alice")
    assert d.validate_token(u.token).id == u.id
    assert d.validate_token("nope") is None
    assert d.validate_token("") is None
    assert d.validate_token(None) is None


def test_overlong_password_rejected(db):
    with pytest.raises(ValueError):
        auth.hash_password("x" * 73)


# -------------------------------------------------------------- messages
def test_store_private_message_assigns_increasing_seq(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    m1 = d.store_message("id-1", a.id, b.id, None, "hi")
    m2 = d.store_message("id-2", b.id, a.id, None, "yo")
    assert (m1.seq, m2.seq) == (1, 2)
    assert m1.sender == "alice" and m1.recipient == "bob"
    assert not isinstance(m1, d.ExistingRecord)


def test_duplicate_msg_id_returns_existing_and_stores_once(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    first = d.store_message("same", a.id, b.id, None, "hello")
    again = d.store_message("same", a.id, b.id, None, "hello")
    assert isinstance(again, d.ExistingRecord)
    assert again.seq == first.seq
    with dbcore.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1


def test_duplicate_returns_original_even_if_payload_differs(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    d.store_message("same", a.id, b.id, None, "original")
    again = d.store_message("same", a.id, b.id, None, "tampered")
    assert again.payload == "original"


def test_exactly_one_of_recipient_or_group_required(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    g = d.create_group("g", a.id)
    with pytest.raises(ValueError):
        d.store_message("x1", a.id, b.id, g.id, "both")
    with pytest.raises(ValueError):
        d.store_message("x2", a.id, None, None, "neither")


def test_unknown_sender_violates_foreign_key_not_treated_as_duplicate(db):
    b = mk(db, "bob")
    with pytest.raises(sqlite3.IntegrityError):
        d.store_message("x", 999, b.id, None, "ghost")


def test_envelopes_match_protocol_spec(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    g = d.create_group("team", a.id)
    priv = d.store_message("p1", a.id, b.id, None, "Hello", "2026-12-04T21:57:16Z")
    grp = d.store_message("g1", a.id, None, g.id, "Team meeting", "2026-12-04T21:58:00Z")
    assert priv.to_envelope() == {
        "type": "msg", "msg_id": "p1", "seq": 1, "sender": "alice",
        "recipient": "bob", "payload": "Hello", "created_at": "2026-12-04T21:57:16Z"}
    assert grp.to_envelope() == {
        "type": "group_msg", "msg_id": "g1", "seq": 2, "sender": "alice",
        "group_id": g.id, "payload": "Team meeting", "created_at": "2026-12-04T21:58:00Z"}


def test_unicode_and_special_characters_round_trip(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    text = "مرحبا | 你好 \\ 'quote' \"dq\"\nline2 😀"
    d.store_message("u1", a.id, b.id, None, text)
    assert d.get_history(a.id, "bob")[0].payload == text


# --------------------------------------------------------------- history
def test_history_is_two_way_ordered_and_excludes_others(db):
    a, b, c = mk(db, "alice"), mk(db, "bob"), mk(db, "carol")
    g = d.create_group("g", a.id)
    d.join_group(g.id, b.id)
    d.store_message("1", a.id, b.id, None, "a->b")
    d.store_message("2", b.id, a.id, None, "b->a")
    d.store_message("3", a.id, c.id, None, "a->c")      # other conversation
    d.store_message("4", a.id, None, g.id, "group")      # not private
    hist = d.get_history(a.id, "bob")
    assert [m.payload for m in hist] == ["a->b", "b->a"]
    assert [m.payload for m in d.get_history(b.id, "alice")] == ["a->b", "b->a"]


def test_history_limit_keeps_newest_in_order(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    for i in range(5):
        d.store_message(f"m{i}", a.id, b.id, None, str(i))
    assert [m.payload for m in d.get_history(a.id, "bob", limit=2)] == ["3", "4"]


def test_history_unknown_user_raises(db):
    a = mk(db, "alice")
    with pytest.raises(d.UnknownUserError):
        d.get_history(a.id, "ghost")


def test_group_history(db):
    a = mk(db, "alice")
    g = d.create_group("g", a.id)
    d.store_message("1", a.id, None, g.id, "one")
    d.store_message("2", a.id, None, g.id, "two")
    assert [m.payload for m in d.get_group_history(g.id)] == ["one", "two"]
    with pytest.raises(d.UnknownGroupError):
        d.get_group_history(999)


# ------------------------------------------------------------------ sync
def test_sync_returns_sent_received_and_member_group_only(db):
    a, b, c = mk(db, "alice"), mk(db, "bob"), mk(db, "carol")
    g = d.create_group("g", a.id)
    d.join_group(g.id, b.id)                               # carol is NOT a member
    d.store_message("1", a.id, b.id, None, "a->b")
    d.store_message("2", c.id, a.id, None, "c->a")
    d.store_message("3", b.id, c.id, None, "b->c")        # alice not involved
    d.store_message("4", b.id, None, g.id, "group msg")
    assert [m.payload for m in d.get_messages_after(a.id, 0)] == ["a->b", "c->a", "group msg"]
    assert [m.payload for m in d.get_messages_after(c.id, 0)] == ["c->a", "b->c"]


def test_sync_respects_last_seen_seq_and_order(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    for i in range(1, 6):
        d.store_message(f"m{i}", a.id, b.id, None, str(i))
    got = d.get_messages_after(b.id, 3)
    assert [m.seq for m in got] == [4, 5]
    assert d.get_messages_after(b.id, 5) == []
    assert d.get_messages_after(b.id, -7)[0].seq == 1      # negative treated as 0


def test_offline_user_receives_missed_messages_on_reconnect(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    d.store_message("1", a.id, b.id, None, "while you were away")
    assert d.get_messages_after(b.id, 0)[0].payload == "while you were away"


# ---------------------------------------------------------------- groups
def test_create_group_adds_creator(db):
    a = mk(db, "alice")
    g = d.create_group("team", a.id)
    assert d.get_group_members(g.id) == [a.id]
    assert d.is_member(g.id, a.id)


def test_join_group_idempotent_and_unknown_group(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    g = d.create_group("team", a.id)
    assert d.join_group(g.id, b.id) is True
    assert d.join_group(g.id, b.id) is True
    assert sorted(d.get_group_members(g.id)) == sorted([a.id, b.id])
    assert d.join_group(999, b.id) is False
    assert d.join_group(g.id, 999) is False  # unknown user


def test_list_groups_flags_membership(db):
    a, b = mk(db, "alice"), mk(db, "bob")
    g1 = d.create_group("mine", a.id)
    g2 = d.create_group("other", b.id)
    got = {x["id"]: x["member"] for x in d.list_groups(a.id)}
    assert got == {g1.id: True, g2.id: False}
    assert d.get_group_member_names(g1.id) == ["alice"]


# ------------------------------------------------------- persistence modes
def test_data_survives_reconnecting_to_same_file(db, tmp_path):
    a, b = mk(db, "alice"), mk(db, "bob")
    d.store_message("1", a.id, b.id, None, "persisted")
    path = dbcore.get_db_path()
    d.configure(None)
    d.configure(path)
    assert d.get_history(a.id, "bob")[0].payload == "persisted"


def test_memory_mode_works_and_is_not_persistent(monkeypatch):
    monkeypatch.setattr(auth, "BCRYPT_ROUNDS", 4)
    d.configure(":memory:")
    try:
        a, b = mk(None, "alice"), mk(None, "bob")
        d.store_message("1", a.id, b.id, None, "ram only")
        assert d.get_history(a.id, "bob")[0].payload == "ram only"
        d.configure(":memory:")  # reconfigure drops the in-memory DB
        assert d.get_user_by_username("alice") is None
    finally:
        d.configure(None)
