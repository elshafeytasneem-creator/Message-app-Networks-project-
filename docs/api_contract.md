# API Contract

## Authentication
- Register and login return `{ "token": "<random-token>", "username": "<username>" }`.
- Passwords are hashed with bcrypt; plaintext passwords are never stored.
- The token is a random string stored in the `users` table.
- Send bearer-style token as `Authorization: Bearer <token>` for protected REST endpoints.
- WebSocket authentication uses `?token=<token>`.

## REST Endpoints

| Method | Path | Auth | Request body | Success | Error responses |
|---|---|---|---|---|---|
| `POST` | `/api/register` | No | `{ "username":"<string>", "password":"<string>" }` | `200 {"token":"<token>","username":"<username>"}` | `400 BAD_FORMAT`, `409 DUPLICATE` |
| `POST` | `/api/login` | No | `{ "username":"<string>", "password":"<string>" }` | `200 {"token":"<token>","username":"<username>"}` | `400 BAD_FORMAT`, `401 UNAUTHORIZED`, `404 UNKNOWN_USER` |
| `GET` | `/api/history?with=<user>` | Bearer token | None | `200 [{"seq":42,"msg_id":"<uuid>","sender":"alice","recipient":"bob","payload":"Hello","created_at":"<timestamp>"}]` | `400 BAD_FORMAT`, `401 UNAUTHORIZED`, `404 UNKNOWN_USER` |
| `GET` | `/api/users` | Bearer token | None | `200 [{"id":1,"username":"alice"}]` | `401 UNAUTHORIZED` |
| `GET` | `/api/groups` | Bearer token | None | `200 [{"id":3,"name":"Team"}]` | `401 UNAUTHORIZED` |
| `POST` | `/api/groups` | Bearer token | `{ "name":"<string>" }` | `201 {"id":3,"name":"Team"}` | `400 BAD_FORMAT`, `401 UNAUTHORIZED` |
| `POST` | `/api/groups/{id}/join` | Bearer token | None | `200 {"id":3,"name":"Team","joined":true}` | `400 BAD_FORMAT`, `401 UNAUTHORIZED`, `404 NOT_IN_GROUP` |
| `GET` | `/stats` | No | None | `200 {"active_connections":<integer>,"messages_sent":<integer>,"messages_received":<integer>,"messages_per_second":<number>,"bytes_sent":<integer>,"bytes_received":<integer>,"bytes_per_second":<number>}` | None |
| `GET` | `/` | No | None | `200 text/html` serving `client/index.html` | `404` if the client file is missing |

### Error Response Format
- REST errors use JSON: `{"type":"error","code":"<code>","detail":"<detail>"}`.
- WebSocket errors use the negotiated codec to express the same fields.

| Code | Meaning |
|---|---|
| `BAD_FORMAT` | Invalid JSON/body/field/query value or malformed WebSocket frame |
| `UNAUTHORIZED` | Missing or invalid token/password |
| `UNKNOWN_USER` | Named user does not exist |
| `NOT_IN_GROUP` | Sender is not a member of the target group |
| `UNKNOWN_PROTO` | WebSocket `proto` value is not `json` or `custom` |
| `DUPLICATE` | `msg_id` already exists; ACK is resubmitted without storage or forwarding |

| Status | Codes |
|---|---|
| `400` | `BAD_FORMAT`, `UNKNOWN_PROTO` |
| `401` | `UNAUTHORIZED` |
| `403` | `NOT_IN_GROUP` |
| `404` | `UNKNOWN_USER` |
| `409` | `DUPLICATE` |
| `500` | Database or unexpected server failure |

## WebSocket Connection Flow
1. The client calls `POST /api/register` or `POST /api/login`.
2. The client keeps `{token, username}` in memory and persistent local state.
3. The client opens `ws://<host>:8000/ws?token=<token>&proto=json|custom`.
4. The server validates `proto`; unknown `proto` sends an error and closes code `1008`.
5. The server validates the token; invalid/missing token sends an error and closes code `1008`.
6. The server adds one active connection for this user.
7. The client immediately sends `sync` with stored `last_seen_seq`, or `0` for a new client.
8. The server replies `sync_batch` with all sent, received, and member-group messages whose `seq` is greater than `last_seen_seq`, ordered by `seq`.
9. The client sends `msg` or `group_msg`, including a client-generated UUID `msg_id`.
10. The server checks for `msg_id` uniqueness.
11. On duplicate, the server resends the existing ACK and performs no DB insert or forwarding.
12. On a new message, the server validates recipient/group membership, stores the message, obtains its `seq`, and sends ACK to the sender.
13. The server forwards the message to eligible online clients.
14. The sender keeps the message pending and resends every 3 seconds until ACK arrives.
15. The server/clients exchange `ping` and `pong` for keepalive.
16. On socket close or process disconnect, the server removes the active connection and no message is marked delivered based only on socket close.

## Delivery and Dedupe Rules
- `msg_id` is a UUID created once by the sender client.
- `seq` is assigned only by SQLite at insert time.
- The database `msg_id` UNIQUE constraint is the final dedupe defence.
- The server checks the DB first for a retransmission.
- A retransmission receives the existing ACK and is not inserted or forwarded.
- The client must not treat a resend as a new message.
- ACK is not a duplicate payload and contains only `msg_id` and `seq`.
- Missing ACK causes client resend after 3 seconds.
- Repeated ACKs are harmless and match one pending `msg_id`.
- A reconnect sync never relies on socket delivery history.

## Sync Rules
- Sync is sent after every connect and reconnect, not only after a long disconnect.
- `last_seen_seq` is the highest `seq` already acknowledged by local client state.
- The server returns `seq > last_seen_seq`.
- Private outbound and inbound messages are included.
- Group messages are included only for groups the user belongs to.
- Results are returned in ascending `seq`.
- The client adds unseen `msg_id` values and skips duplicates already present.

## Module Interfaces

| Caller | Callee/module | Function | Parameters | Return |
|---|---|---|---|---|
| M4 `api_routes.py` | M4 database | `register_user(username, password_hash)` | `username: str`, `password_hash: str` | `UserRecord` or `DUPLICATE` |
| M4 `api_routes.py` | M4 database | `verify_login(username, password_hash_candidate)` | `username: str`, `password_hash_candidate: str` | `UserRecord \| None` |
| M1 server/router | M4 database | `validate_token(token)` | `token: str` | `UserRecord \| None` |
| M1 ACK/router | M4 database | `store_message(msg_id, sender_id, recipient_id, group_id, payload, created_at)` | `msg_id: str`, `sender_id: int`, `recipient_id: int \| None`, `group_id: int \| None`, `payload: str`, `created_at: str` | `MessageRecord \| ExistingRecord` |
| M1 sync | M4 database | `get_messages_after(user_id, last_seen_seq)` | `user_id: int`, `last_seen_seq: int` | `list[MessageRecord]` |
| M2/M1 history | M4 database | `get_history(user_id, with_username)` | `user_id: int`, `with_username: str` | `list[MessageRecord]` |
| M4 `api_routes.py` | M4 database | `create_group(name)` | `name: str` | `GroupRecord` |
| M4 `api_routes.py` | M4 database | `join_group(group_id, user_id)` | `group_id: int`, `user_id: int` | `bool` |
| M1 router | M4 database | `get_group_members(group_id)` | `group_id: int` | `list[int]` |
| M1 router | M4 database | `get_user_by_username(username)` | `username: str` | `UserRecord \| None` |
| M1 stats integration | M4 `stats.py` | `snapshot()` | None | `dict` |
| M4 dashboard | M1 server | `GET /stats` | HTTP request | `StatsSnapshot` JSON |
| M3 Python codec | M1 router | `decode_text(frame, direction)` | `frame: str`, `direction: str` | `dict` or `BAD_FORMAT` |
| M3 Python codec | M1 router | `encode_json(envelope)` | `envelope: dict` | `str` |
| M3 Python codec | M1 router | `encode_custom(envelope)` | `envelope: dict` | `str` |
| M2 JavaScript codec | M1 WebSocket | `decode_server_frame(text)` | `text: str` | `dict` or `BAD_FORMAT` |
| M2 JavaScript codec | M1 WebSocket | `encode_client_frame(envelope)` | `envelope: dict` | `str` |
