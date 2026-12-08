# M4 integration notes (for M1, M2, M3)

Everything below is already implemented and unit-tested (`python -m pytest tests`).

## M1: wiring into `server/main.py`
```python
from server.api_routes import router      # REST + /stats + /dashboard
from server import stats                  # metrics hooks
import database as db                     # DB functions

app.include_router(router)                # no other setup; schema is created on first use
```

### Database functions you call (all in `database`)
| Need | Call | Returns |
|---|---|---|
| WebSocket `?token=` check | `db.validate_token(token)` | `UserRecord(id, username, token)` or `None` |
| Resolve `recipient` name | `db.get_user_by_username(name)` | `UserRecord` or `None` |
| Group membership check | `db.is_member(group_id, user_id)` | `bool` |
| Group fan-out targets | `db.get_group_members(group_id)` | `list[int]` user ids |
| Store a message | `db.store_message(msg_id, sender_id, recipient_id, group_id, payload, created_at=None)` | `MessageRecord`, or `ExistingRecord` if `msg_id` was already stored |
| Offline sync | `db.get_messages_after(user_id, last_seen_seq)` | `list[MessageRecord]`, ascending `seq` |

* `store_message`: exactly one of `recipient_id` / `group_id` must be set. For a duplicate,
  **resend the ACK with `rec.seq`; do not forward again**. Also compare `rec.sender_id` with the
  sender, so someone cannot replay another user's `msg_id`.
* `rec.to_envelope()` gives the server-to-client dict exactly as in `docs/protocol_spec.md`
  (`msg` or `group_msg`). Pass it to M3's `encode_json` / `encode_custom`; for `sync_batch`,
  use `[r.to_envelope() for r in records]`.
* DB calls are blocking. Inside `async` code use `await run_in_threadpool(db.store_message, ...)`.

### Stats hooks
```python
stats.on_connect(proto)               # after the socket is accepted and authenticated ("json" / "custom")
stats.on_disconnect(proto)            # in the handler's `finally`
stats.on_receive(len(frame.encode())) # every inbound frame
stats.on_send(len(frame.encode()))    # every outbound frame (group fan-out: once per recipient)
```

### Persistence off (for the comparison)
`CHAT_DB_PATH=:memory:` before starting uvicorn runs the identical code against RAM.
Otherwise `DB_PATH` from `server/config.py` is used (override: `CHAT_DB_PATH=somefile.db`).

## M2: REST calls
| Call | Notes |
|---|---|
| `POST /api/register`, `POST /api/login` | `{username, password}` -> `{token, username}`. Usernames are lower-cased (3-32 chars of `a-z 0-9 _ . -`), password 4-72 bytes. |
| `GET /api/users` | `[{id, username}]` (everyone, including you) |
| `GET /api/groups` | `[{id, name, member}]`: **all** groups; `member` says whether you joined (extra field) |
| `POST /api/groups` `{name}` | 201; the creator is auto-joined |
| `POST /api/groups/{id}/join` | idempotent |
| `GET /api/history?with=<user>` | private chat, oldest first |
| `GET /api/history?group_id=<id>` | group chat (extension; members only). Both accept `&limit=<n>` for the newest n |

Send `Authorization: Bearer <token>`. Errors: `{"type":"error","code":...,"detail":...}`.
The same account can log in on several phones: the token is reused.
Dashboard for the TA: `http://<laptop-ip>:8000/dashboard`.

## M3
* Raw store/sync/group-DB numbers: `python benchmarks/db_benchmark.py --out benchmarks/results`
  writes `db_comparison.json` and `.md` for `performance_results.md`.
* End-to-end persistence ON vs OFF and group fan-out latency at sizes 2/5/10/20 need your
  `performance.py` against a running server (OFF = start the server with `CHAT_DB_PATH=:memory:`).

## Deviations / ambiguities in `docs/api_contract.md` (please confirm as a team)
1. `verify_login(username, password_hash_candidate)`: bcrypt hashes are salted, so they cannot be
   compared as hashes. It is implemented as `verify_login(username, password)` (plaintext in, `bcrypt.checkpw`).
2. `register_user` raises `DuplicateUserError` instead of returning a `DUPLICATE` value.
3. `NOT_IN_GROUP` is 404 in the endpoint table but 403 in the status table. Implemented: joining or
   reading a **non-existent** group -> 404, reading a group's history as a **non-member** -> 403.
4. `GET /api/groups` returns all groups (with `member`) so users can find groups to join.
5. 500 errors use code `SERVER_ERROR` (the contract lists no code for 500).
