# M4 integration notes

The application entry point is `python -m server.server`. The server mounts the
REST router without a prefix because its route paths already include `/api`;
the router is included before the final static-file mount. It owns the single
`/stats` and `/dashboard` routes.

## Database and authentication

The WebSocket layer uses the real modules:

| Need | Function | Returns |
|---|---|---|
| Validate `?token=` | `database.database.validate_token(token)` | `UserRecord` or `None` |
| Resolve a user | `database.database.get_user_by_username(username)` | `UserRecord` or `None` |
| Resolve an ID | `database.database.get_user_by_id(user_id)` | `UserRecord` or `None` |
| Resolve a group | `database.groups.get_group(group_id)` | `GroupRecord` or `None` |
| Get group fan-out targets | `database.groups.get_group_members(group_id)` | `list[int]` |
| Store a message | `database.message_history.store_message(...)` | `MessageRecord` or `ExistingRecord` |
| Find an existing ID | `database.message_history.get_message_by_msg_id(msg_id)` | `MessageRecord` or `None` |
| Offline sync | `database.message_history.get_messages_after(user_id, seq, limit)` | ascending `list[MessageRecord]` |

These database functions are synchronous. The WebSocket seam uses
`server.dependencies.call_maybe_async`, which runs synchronous functions in a
worker thread and awaits asynchronous functions directly. REST handlers also
use FastAPI's thread pool for blocking calls.

The server takes the sender identity only from the authenticated connection.
It lowercases private recipient names before lookup, checks that a repeated
`msg_id` belongs to the same sender and target, and rejects a conflicting ID
with `BAD_FORMAT`. A valid retry gets the original ACK and is not stored or
forwarded again.

`get_messages_after` accepts an optional SQL limit. The server requests 201
records, sends at most 200, and further shrinks a batch when needed to fit the
selected codec's 32,768-byte frame limit. `has_more` is set whenever more
records remain, including when a page is shortened by the frame limit. The
client continues from the highest sequence in that batch until `has_more` is
false.

## Codecs

`server.dependencies.CodecAdapter` selects `protocols.json_protocol` or
`protocols.custom_protocol` for the whole connection. The matching browser
codecs are in `client/codecs.js`; `tests/test_protocol_parity.py` invokes them
with Node and compares client frames, server frames, and sync batches against
the Python outputs.

## Stats hooks

The WebSocket endpoint calls `stats.on_connect(proto)` after authentication,
`stats.on_disconnect(proto)` in cleanup, and records each received and
successfully sent text frame. M4's `/stats` snapshot counts frames, UTF-8 bytes,
and rates over its five-second window; dashboard-only totals are included.

## REST decisions

- Unknown usernames and wrong passwords both return `401 UNAUTHORIZED`.
- Group create returns `{id,name}`; join returns `{id,name,joined}`.
- Unknown groups return `404 GROUP_NOT_FOUND`; a non-member reading an existing
  group's history gets `403 NOT_IN_GROUP`.
- `GET /api/history?group_id=<id>` is the implemented group-history route.
- `GET /api/groups` lists all groups and includes the caller's `member` boolean.
- Register/login reuse the user's token, allowing simultaneous devices.

The dashboard is available at `http://<laptop-ip>:8000/dashboard`.
`CHAT_DB_PATH=:memory:` selects in-memory storage; otherwise the server uses
`DB_PATH` from `server/config.py` unless `CHAT_DB_PATH` overrides it.
