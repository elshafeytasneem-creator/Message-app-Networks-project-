# Protocol Specification

## Common Rules
- `msg_id` is a UUID string created by the sender client.
- `seq` is a positive integer assigned by SQLite when a message is stored.
- WebSocket text frames use exactly one of the two codecs below for the entire connection.
- Protocol JSON: UTF-8 JSON object with no trailing newline.
- Protocol B: UTF-8 text frame.

## Message Types
| Type | Direction | Purpose |
|---|---|---|
| `msg` | Client to server, server to client | Private message |
| `group_msg` | Client to server, server to client | Group message |
| `ack` | Server to client | Confirms storage and delivery of a `msg_id` |
| `sync` | Client to server | Requests messages after `last_seen_seq` |
| `sync_batch` | Server to client | Returns ordered missed messages |
| `ping` | Either direction | Keepalive request |
| `pong` | Either direction | Keepalive response |
| `error` | Server to client | Rejected command or malformed frame |

## Protocol A: Verbose JSON
- An envelope is a JSON object.
- Required envelope fields are listed below.
- Extra fields are rejected.
- JSON numbers must be integers where specified.
- Strings must be UTF-8 text and must not be empty where marked.
- The client may send private/group fields in the send direction; the server must add `seq`, `sender`, and `created_at` in the receive direction.

| Type | Required fields for client send | Required fields for server send |
|---|---|---|
| `msg` | `type`, `msg_id`, `recipient`, `payload` | `type`, `msg_id`, `seq`, `sender`, `recipient`, `payload`, `created_at` |
| `group_msg` | `type`, `msg_id`, `group_id`, `payload` | `type`, `msg_id`, `seq`, `sender`, `group_id`, `payload`, `created_at` |
| `ack` | None | `type`, `msg_id`, `seq` |
| `sync` | `type`, `last_seen_seq` | None |
| `sync_batch` | None | `type`, `messages`, `has_more` |
| `ping` | `type` | `type` |
| `pong` | `type` | `type` |
| `error` | None | `type`, `code`, `detail` |

### Protocol A Examples
```text
msg client-to-server:
{"type":"msg","msg_id":"7c9e6679-7425-40de-944b-e07fc1f90ae7","recipient":"bob","payload":"Hello"}

msg server-to-client:
{"type":"msg","msg_id":"7c9e6679-7425-40de-944b-e07fc1f90ae7","seq":42,"sender":"alice","recipient":"bob","payload":"Hello","created_at":"2026-12-04T21:57:16Z"}

group_msg client-to-server:
{"type":"group_msg","msg_id":"8b8e4b5d-6a7f-4cb2-ae5a-2f2e9aa4b1cc","group_id":3,"payload":"Team meeting"}

group_msg server-to-client:
{"type":"group_msg","msg_id":"8b8e4b5d-6a7f-4cb2-ae5a-2f2e9aa4b1cc","seq":43,"sender":"alice","group_id":3,"payload":"Team meeting","created_at":"2026-12-04T21:58:00Z"}

ack:
{"type":"ack","msg_id":"7c9e6679-7425-40de-944b-e07fc1f90ae7","seq":42}

sync:
{"type":"sync","last_seen_seq":41}

sync_batch:
{"type":"sync_batch","messages":[{"type":"msg","msg_id":"7c9e6679-7425-40de-944b-e07fc1f90ae7","seq":42,"sender":"alice","recipient":"bob","payload":"Hello","created_at":"2026-12-04T21:57:16Z"}],"has_more":false}

ping:
{"type":"ping"}

pong:
{"type":"pong"}

error:
{"type":"error","code":"BAD_FORMAT","detail":"Missing msg_id"}
```

## Protocol B: Compact Custom Delimited Text
- A frame starts with `C1`.
- Fields are separated by the ASCII pipe character `|`.
- Format: `C1|<type>|<field>=<escaped-value>|...|PAYLOAD=<escaped-payload>`
- `PAYLOAD` is always the final field and only appears for message payload or error detail.
- Field names and field values are ASCII except escaped payload text.
- Unknown field names, duplicate fields, missing required fields, extra fields, or an invalid escape make the frame malformed.
- `C1|ping` and `C1|pong` are also valid because they require no fields.
- Server and client direction rules are the same as Protocol A.

| Type | Required fields for client send | Required fields for server send |
|---|---|---|
| `msg` | `msg_id`, `recipient`, `PAYLOAD` | `msg_id`, `seq`, `sender`, `recipient`, `PAYLOAD`, `created_at` |
| `group_msg` | `msg_id`, `group_id`, `PAYLOAD` | `msg_id`, `seq`, `sender`, `group_id`, `PAYLOAD`, `created_at` |
| `ack` | None | `msg_id`, `seq` |
| `sync` | `last_seen_seq` | None |
| `sync_batch` | None | `count`, `has_more`, `PAYLOAD` |
| `ping` | None | None |
| `pong` | None | None |
| `error` | None | `code`, `PAYLOAD` |

### Escaping Rules
- Escape a backslash as `\\`.
- Escape a pipe as `\|`.
- Escape a newline as `\n`.
- Escape a carriage return as `\r`.
- Escape equals signs only inside payload text as `\e`; equals in field values is otherwise escaped only if in payload.
- Escaping is permitted only for `PAYLOAD` and string values. Integer, `seq`, `count`, `group_id`, and `last_seen_seq` fields contain decimal digits only.
- The parser reads the `C1` marker and type, then requires exactly the field set for that type/direction.
- `PAYLOAD` must be the last pipe-separated field. Its remainder is unescaped by decoding `\\`, `\|`, `\n`, `\r`, and `\e`.
- Any other `\x` sequence is malformed.
- Non-ASCII text is UTF-8. The parser rejects a NUL character and a payload longer than the implementation limit.

### Protocol B Examples
```text
msg client-to-server:
C1|msg|msg_id=7c9e6679-7425-40de-944b-e07fc1f90ae7|recipient=bob|PAYLOAD=Hello

msg server-to-client:
C1|msg|msg_id=7c9e6679-7425-40de-944b-e07fc1f90ae7|seq=42|sender=alice|recipient=bob|created_at=2026-12-04T21:57:16Z|PAYLOAD=Hello

group_msg client-to-server:
C1|group_msg|msg_id=8b8e4b5d-6a7f-4cb2-ae5a-2f2e9aa4b1cc|group_id=3|PAYLOAD=Team\|meeting

group_msg server-to-client:
C1|group_msg|msg_id=8b8e4b5d-6a7f-4cb2-ae5a-2f2e9aa4b1cc|seq=43|sender=alice|group_id=3|created_at=2026-12-04T21:58:00Z|PAYLOAD=Team\|meeting

ack:
C1|ack|msg_id=7c9e6679-7425-40de-944b-e07fc1f90ae7|seq=42

sync:
C1|sync|last_seen_seq=41

sync_batch:
C1|sync_batch|count=1|has_more=false|PAYLOAD=C1\|msg\|msg_id=7c9e6679-7425-40de-944b-e07fc1f90ae7\|seq=42\|sender=alice\|recipient=bob\|created_at=2026-12-04T21:57:16Z\|PAYLOAD=Hello

ping:
C1|ping

pong:
C1|pong

error:
C1|error|code=BAD_FORMAT|PAYLOAD=Missing\|msg_id
```

## Negotiation
- URL: `ws://<host>:8000/ws?token=<token>&proto=json|custom`.
- `proto=json` selects Protocol A for the entire connection.
- `proto=custom` selects Protocol B for the entire connection.
- Unknown `proto` closes the socket with Protocol A `{"type":"error","code":"UNKNOWN_PROTO","detail":"Unknown protocol"}` where JSON can be sent, then close code `1008`.
- Invalid or missing token closes the socket with the negotiated codec and code `UNAUTHORIZED`, detail `Invalid token`, then close code `1008`.
- A connection cannot mix Protocol A and Protocol B.

## Validation Rules
- All unknown types are `BAD_FORMAT`.
- `msg_id` must be a valid UUID string.
- `seq` and `last_seen_seq` must be non-negative decimal integers.
- `group_id`, `recipient`, `sender`, and `created_at` must satisfy the message direction/type rules.
- Private messages require `recipient`; group messages require `group_id`.
- A private message must not include `group_id`, and a group message must not include `recipient`.
- Private-message recipient names are resolved case-insensitively and server responses use the canonical lowercase username.
- A group message for a nonexistent group receives `GROUP_NOT_FOUND`; a sender who is not a member receives `NOT_IN_GROUP`.
- `sync.messages` must be in strictly increasing `seq` order.
- A repeated `msg_id` receives the original ACK and is not stored or forwarded again; it does not produce a WebSocket `DUPLICATE` error.

## ACK and Sync
- ACK fields: Protocol A `{"type":"ack","msg_id":"<uuid>","seq":<integer>}` or Protocol B `C1|ack|msg_id=<uuid>|seq=<integer>`.
- The client retains sent messages pending until ACK arrives.
- ACK timeout is 3 seconds; resend is stopped only after ACK.
- `sync` fields: Protocol A `{"type":"sync","last_seen_seq":<integer>}` or Protocol B `C1|sync|last_seen_seq=<integer>`.
- `sync_batch` contains private, sent, and member-group messages with `seq > last_seen_seq`, in ascending `seq`.
- Each sync batch contains at most 500 by default messages and must fit within the selected codec's 32,768-byte frame limit, so frame size can require fewer than 500 messages. `has_more` is true when additional messages remain. If it is true, the client immediately sends another sync starting from the highest sequence in the received batch; it repeats until `has_more` is false.
- The client sends sync immediately after connect/reconnect, starting from zero. It advances its durable cursor only after processing an ordered sync batch; live messages and ACKs do not advance that cursor. This lets a later sync recover a lower-sequence live message that arrived out of order. Already-known `msg_id` values are skipped.
- Reusing a stored `msg_id` from another sender, or for a different recipient/group, is rejected with `BAD_FORMAT`. A matching retry from the original sender receives the original ACK and is not stored or forwarded again.

## Size Comparison
The following represents identical private message text.

| Item | Protocol A | Protocol B |
|---|---:|---:|
| `msg_id` | UUID text | UUID text |
| Sender identity | `"sender":"alice"` | `sender=alice` only in server-to-client form |
| Payload | `"payload":"Hello"` | `PAYLOAD=Hello` |
| Example client frame | 98 bytes in UTF-8 with compact JSON separators | 78 bytes in UTF-8 with the exact example fields |

The values are used for a byte-count comparison; implementations must measure actual benchmark bytes.

## Current extensions
Server control notification `directory_changed` (JSON object or `C1|directory_changed`) prompts directory refresh. Payload escaping preserves Unicode and multiline text; both codecs enforce frame limits. Clients replay paginated history on reconnect and deduplicate by message ID; live sequence observations are not safe replay checkpoints.

Final release: reconnect starts replay at sequence zero; continuation uses the highest sequence in the preceding batch. Group membership is invitation-only; all members can leave and ownership transfers when the owner leaves.
