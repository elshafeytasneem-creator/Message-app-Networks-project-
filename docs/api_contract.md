# API Contract

## Authentication
- Register and login return `{ "token": "<random-token>", "username": "<username>" }`.
- Usernames are ASCII, 3-32 characters, and contain only lowercase letters, digits, `_`, `.`, or `-`. Registration and login normalize the supplied username to lowercase before validation and lookup. Store the normalized username; whenever a response includes a username, return this canonical lowercase form.
- Passwords are 4-72 bytes when UTF-8 encoded. Reject values outside this range; never truncate them. The API accepts the plaintext password over the request and passes it only to the authentication/database layer for verification. Registration stores a bcrypt hash; login verifies the candidate against the stored hash with bcrypt. Plaintext passwords are never stored or logged.
- A random bearer token is generated at registration and stored per user in `users.token`. Successful logins reuse that user's existing token; simultaneous devices may use it to open separate connections. There is no per-device session or logout/revocation endpoint in this contract. Clearing a client's copy does not revoke the token; token revocation requires an administrative/database action.
- Send bearer-style token as `Authorization: Bearer <token>` for protected REST endpoints.
- WebSocket authentication uses `?token=<token>`.

## REST Endpoints

| Method | Path | Auth | Request body | Success | Error responses |
|---|---|---|---|---|---|
| `POST` | `/api/register` | No | `{ "username":"<string>", "password":"<string>" }` | `200 {"token":"<token>","username":"<canonical-lowercase-username>"}` | `400 BAD_FORMAT`, `409 DUPLICATE` |
| `POST` | `/api/login` | No | `{ "username":"<string>", "password":"<string>" }` | `200 {"token":"<token>","username":"<canonical-lowercase-username>"}` | `400 BAD_FORMAT`, `401 UNAUTHORIZED` |
| `GET` | `/api/history?with=<user>` | Bearer token | None | `200 [{"seq":42,"msg_id":"<uuid>","sender":"alice","recipient":"bob","payload":"Hello","created_at":"<timestamp>"}]` | `400 BAD_FORMAT`, `401 UNAUTHORIZED`, `404 UNKNOWN_USER` |
| `GET` | `/api/users` | Bearer token | None | `200 [{"id":1,"username":"alice"}]` | `401 UNAUTHORIZED` |
| `GET` | `/api/groups` | Bearer token | None | `200 [{"id":3,"name":"Team","member":true,"is_creator":false}]` | `401 UNAUTHORIZED` |
| `POST` | `/api/groups` | Bearer token | `{ "name":"<string>", "members":["alice"] }` | `201 {"id":3,"name":"Team"}` | `400 BAD_FORMAT`, `401 UNAUTHORIZED` |
| `POST` | `/api/groups/{id}/invite` | Bearer token | `{ "members":["alice"] }` | `200 {"id":3,"invited":true}` | `403 NOT_IN_GROUP`, `404 GROUP_NOT_FOUND` or `UNKNOWN_USER`, `400 BAD_FORMAT` |
| `POST` | `/api/groups/{id}/leave` | Bearer token | None | `200 {"id":3,"left":true}` | `404 GROUP_NOT_FOUND` |
| `GET` | `/api/history?group_id=<id>` | Bearer token | None | `200 [{"seq":42,"msg_id":"<uuid>","sender":"alice","group_id":3,"payload":"Hello","created_at":"<timestamp>"}]` | `400 BAD_FORMAT`, `401 UNAUTHORIZED`, `403 NOT_IN_GROUP`, `404 GROUP_NOT_FOUND` |
| `GET` | `/stats` | No | None | `200` with the seven contract counters plus M4 dashboard fields | None |
| `GET` | `/` | No | None | `200 text/html` serving `client/index.html` | `404` if the client file is missing |

### Error Response Format
- REST errors use JSON: `{"type":"error","code":"<code>","detail":"<detail>"}`.
- WebSocket errors use the negotiated codec to express the same fields.
- HTTP status mappings below apply to REST responses. WebSocket errors carry the listed code without an HTTP status.
- Failed login returns the same `401 UNAUTHORIZED` for an unknown username and an incorrect password.
- `GET /api/groups` returns only current memberships, with `member:true` and `is_creator` indicating current ownership.
- Creation adds the creator and invited usernames immediately. Only the current owner may invite; every member may leave. No public join endpoint exists.
- Group history is available only to members. A nonexistent group returns `404 GROUP_NOT_FOUND`; an existing group the caller has not joined returns `403 NOT_IN_GROUP`.
- WebSocket private-message recipient names are resolved case-insensitively; the server routes to and returns the canonical username. For a group message, return `GROUP_NOT_FOUND` for a nonexistent group and `NOT_IN_GROUP` when the sender is not a member.
- `/stats` counts every successfully received or sent WebSocket text frame, including sync and keepalive frames. Byte totals use the UTF-8 frame length; rates use the combined sent/received frames and bytes over M4's five-second sliding window. Its dashboard fields include `peak_connections`, `total_connections`, `connections_by_proto`, `uptime_seconds`, and `window_seconds`.

| Code | Meaning |
|---|---|
| `BAD_FORMAT` | Invalid JSON/body/field/query value or malformed WebSocket frame |
| `UNAUTHORIZED` | Missing or invalid token/password |
| `UNKNOWN_USER` | Named user does not exist |
| `GROUP_NOT_FOUND` | The requested group does not exist |
| `NOT_IN_GROUP` | The authenticated user is not a member of the existing group |
| `UNKNOWN_PROTO` | WebSocket `proto` value is not `json` or `custom` |
| `DUPLICATE` | Registration username already exists |

| Status | Codes |
|---|---|
| `400` | `BAD_FORMAT` |
| `401` | `UNAUTHORIZED` |
| `403` | `NOT_IN_GROUP` |
| `404` | `UNKNOWN_USER`, `GROUP_NOT_FOUND` |
| `409` | `DUPLICATE` |
| `500` | Database or unexpected server failure |

## WebSocket Connection Flow
1. The client calls `POST /api/register` or `POST /api/login`.
2. The client keeps `{token, username}` in memory and persistent local state.
3. The client opens `ws://<host>:8000/ws?token=<token>&proto=json|custom`.
4. The server validates `proto`; unknown `proto` sends an error and closes code `1008`.
5. The server validates the token; invalid/missing token sends an error and closes code `1008`.
6. The server adds an active connection for this user. A user may have multiple simultaneous connections (for example, on multiple devices); each is tracked separately and receives applicable fan-out.
7. The client immediately sends `sync` with `last_seen_seq=0` for full replay.
8. The server replies `sync_batch` with sent, received, and member-group messages whose `seq` is greater than `last_seen_seq`, ordered by `seq`. A batch contains at most 500 by default messages and stays within the negotiated codec's frame-size limit, so it may contain fewer than 500.
9. When `has_more` is true, the client immediately sends another `sync` using the highest `seq` in the received batch. It continues until `has_more` is false.
10. The client sends `msg` or `group_msg`, including a client-generated UUID `msg_id`.
11. The server checks for `msg_id` uniqueness.
12. On duplicate, the server resends the existing ACK and performs no DB insert or forwarding.
13. On a new message, the server validates recipient/group membership, stores the message, obtains its `seq`, and sends ACK to the sender.
14. The server forwards the message to eligible online clients.
15. The sender keeps the message pending and resends every 3 seconds until ACK arrives.
16. The server/clients exchange `ping` and `pong` for keepalive.
17. On socket close or process disconnect, the server removes the active connection and no message is marked delivered based only on socket close.

## Delivery and Dedupe Rules
- `msg_id` is a UUID created once by the sender client.
- `seq` is assigned only by SQLite at insert time.
- The database `msg_id` UNIQUE constraint is the final dedupe defence.
- The server checks the DB first for a retransmission.
- A retransmission receives the existing ACK and is not inserted or forwarded; it does not produce a `DUPLICATE` error.
- The client must not treat a resend as a new message.
- ACK is not a duplicate payload and contains only `msg_id` and `seq`.
- Missing ACK causes client resend after 3 seconds.
- Repeated ACKs are harmless and match one pending `msg_id`.
- A reconnect sync never relies on socket delivery history.

## Sync Rules
- Sync is sent after every connect and reconnect, not only after a long disconnect.
- `last_seen_seq` starts at zero on reconnect and advances through ordered continuation batches. Live messages and ACKs do not advance the durable sync cursor.
- The server returns `seq > last_seen_seq`.
- Each batch contains at most 500 by default messages and must fit within the selected codec's maximum frame size; frame size can require smaller batches.
- If `has_more` is true, the client immediately requests the next batch from the highest sequence in the current batch, repeating until false.
- Private outbound and inbound messages are included.
- Group messages are included only for groups the user belongs to.
- Results are returned in ascending `seq`.
- The client adds unseen `msg_id` values and skips duplicates already present.

## Module Interfaces

| Caller | Callee/module | Function | Parameters | Return |
|---|---|---|---|---|
| M4 `api_routes.py` | M4 database | `register_user(username, password_hash)` | `username: str`, `password_hash: str` | `UserRecord` or `DUPLICATE`; stores the canonical lowercase username |
| M4 `api_routes.py` | M4 database | `verify_login(username, password_candidate)` | `username: str`, `password_candidate: str` | `UserRecord \| None`; verifies with bcrypt and returns the canonical lowercase username |
| M1 server/router | M4 database | `validate_token(token)` | `token: str` | `UserRecord \| None` |
| M1 ACK/router | M4 database | `store_message(msg_id, sender_id, recipient_id, group_id, payload, created_at)` | `msg_id: str`, `sender_id: int`, `recipient_id: int \| None`, `group_id: int \| None`, `payload: str`, `created_at: str` | `MessageRecord \| ExistingRecord` |
| M1 sync | M4 database | `get_messages_after(user_id, last_seen_seq)` | `user_id: int`, `last_seen_seq: int` | `list[MessageRecord]` |
| M2/M1 history | M4 database | `get_history(user_id, with_username)` | `user_id: int`, `with_username: str` | `list[MessageRecord]` |
| M4 `api_routes.py` | M4 database | `create_group(name, creator_user_id)` | `name: str`, `creator_user_id: int` | `GroupRecord`; atomically makes the creator a member |
| M4 REST | database/groups.py | `invite_members` / `leave_group` | Group ID, authenticated user ID, invitee IDs for invite | Membership update; ownership transfer on leave |
| M4 `api_routes.py` | M4 database | `list_groups(user_id)` | `user_id: int` | `list[GroupListingRecord]` with `id`, `name`, and `member`, `is_creator` |
| M4 REST/M1 router | M4 database | `get_group(group_id)` | `group_id: int` | `GroupRecord \| None` |
| M4 `api_routes.py` | M4 database | `get_group_history(user_id, group_id)` | `user_id: int`, `group_id: int` | `list[MessageRecord]`, `GROUP_NOT_FOUND`, or `NOT_IN_GROUP`; enforces membership |
| M1 router | M4 database | `get_group_members(group_id)` | `group_id: int` | `list[int]` |
| M1 router | M4 database | `get_user_by_username(username)` | `username: str` | `UserRecord \| None`; performs canonical lowercase lookup |
| M1 stats integration | M4 `stats.py` | `snapshot()` | None | `dict` |
| M4 dashboard | M1 server | `GET /stats` | HTTP request | `StatsSnapshot` JSON |
| M3 Python codec | M1 router | `decode_text(frame, direction)` | `frame: str`, `direction: str` | `dict` or `BAD_FORMAT` |
| M3 Python codec | M1 router | `encode_json(envelope)` | `envelope: dict` | `str` |
| M3 Python codec | M1 router | `encode_custom(envelope)` | `envelope: dict` | `str` |
| M2 JavaScript codec | M1 WebSocket | `decode_server_frame(text)` | `text: str` | `dict` or `BAD_FORMAT` |
| M2 JavaScript codec | M1 WebSocket | `encode_client_frame(envelope)` | `envelope: dict` | `str` |

Authenticated `GET /api/session` returns `database_id` and `username`. Database identity survives server restarts but changes on database recreation. `directory_changed` is an unsolicited control frame; consumers must not count it as a chat message.
