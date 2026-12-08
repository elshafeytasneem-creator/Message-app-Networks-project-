## M4: Database, Authentication, Features, and Dashboard
**Owner: M4**

### Database design (SQLite)
- Four tables: `users`, `messages`, `groups`, `group_members` (`database/schema.sql`, `docs/db_schema.md`).
- `messages.seq` is an `AUTOINCREMENT` key: it gives one global order, and clients sync with `seq > last_seen_seq`.
- `messages.msg_id` is `UNIQUE`: the last line of defence against duplicates. A retransmission is
  detected on insert and answered with the original `seq`, so there is no loss and no duplication.
- A `CHECK` makes every message either private (`recipient_id`) or group (`group_id`), never both.
- Foreign keys are on; indexes on `(recipient_id, seq)`, `(group_id, seq)`, `(sender_id, seq)`.
- Short-lived connection per call plus WAL mode: safe from FastAPI's worker threads.

### Authentication
- Passwords are hashed with bcrypt (random salt, cost 12); plaintext is never stored or logged.
- A 256-bit random token is issued at register/login, stored in `users.token`, and reused across
  devices so one account works on several phones.
- REST uses `Authorization: Bearer <token>`; the WebSocket uses `?token=` and `validate_token()`.

### Additional features
- **Persistence and history:** every message is stored before it is ACKed; `GET /api/history` and
  the `sync` query return the full history on any device after login.
- **Group chat:** create/join over REST; `get_group_members()` gives the fan-out list; group
  messages are stored once and delivered to every member, online or via sync later.
- **Comparison (persistence ON vs OFF):** store latency, mean / p95: `___ / ___` ms (disk) vs `___ / ___` ms (RAM).
- **Comparison (group fan-out):** end-to-end latency at group sizes 2 / 5 / 10 / 20: `___ / ___ / ___ / ___` ms.
  Source: `benchmarks/db_benchmark.py` and M3's `performance.py` (`benchmarks/results/`).

### REST API and monitoring
- `api_routes.py`: register, login, users, history (private and group), groups, join. All errors use
  one JSON shape `{type, code, detail}` with the contract status codes.
- `server/stats.py`: active and peak connections, connections per protocol, messages and bytes in
  each direction, and messages/s and bytes/s over a 5 s sliding window.
- `GET /stats` returns the JSON; `/dashboard` (`client/dashboard.html`) polls it every second and
  draws a 60 s chart. It has no external dependencies, so it works on a hotspot without internet.

### Testing
- `tests/test_database.py`, `test_api.py`, `test_stats.py`: 57 tests (schema, bcrypt, tokens, dedupe,
  history, sync, groups, every endpoint's status code and error format, rate windows).
