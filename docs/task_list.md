# Phase 0 and Phase 1 Task Checklist

## M1: Server, Networking, WebSocket Manager
- [ ] Review and freeze `docs/api_contract.md` interfaces.
  - Acceptance: M1 uses the listed function names and return shapes.
- [ ] Implement WebSocket connection validation and codec selection.
  - Acceptance: `json` and `custom` connect; unknown proto and invalid token close with code `1008`.
- [ ] Implement the WebSocket manager and router.
  - Acceptance: simultaneous clients route private/group frames and remove closed sockets.
- [ ] Implement ACK and dedupe.
  - Acceptance: duplicate `msg_id` resends ACK and no duplicate DB insert or forward occurs.
- [ ] Implement sync delivery.
  - Acceptance: a client receive is correct for every message with `seq > last_seen_seq`.
- [ ] Finalize `server/config.py` and `docs/network_setup.md`.
  - Acceptance: defaults match port `8000`, DB `chat.db`, ACK `3 s`, and reconnect backoff.

## M2: Client UI and Reconnect
- [ ] Build `client/index.html` and mobile CSS.
  - Acceptance: login/register, users/groups, history, chat, and status work on a phone.
- [ ] Implement Protocol A and Protocol B frame handling in `ws_client.js`.
  - Acceptance: the selected codec is used for every frame.
- [ ] Implement pending-message ACK tracking and resend.
  - Acceptance: each pending message resends after 3 seconds until ACK.
- [ ] Implement reconnect backoff and immediate sync.
  - Acceptance: delays follow `1,2,4,8,10` seconds and sync sends `last_seen_seq`.
- [ ] Implement local dedupe.
  - Acceptance: a `msg_id` already stored locally is skipped.
- [ ] Prepare the demo script and network evidence.
  - Acceptance: the script exercises private, group, reconnect, duplicate, and multiple clients.

## M3: Protocol Codecs and Benchmarks
- [ ] Implement Protocol A JSON codec in Python.
  - Acceptance: every envelope type validates and encodes/decodes.
- [ ] Implement Protocol B custom codec in Python.
  - Acceptance: escaping, payload-last parsing, and malformed rejection are tested.
- [ ] Implement matching JavaScript codecs.
  - Acceptance: browser frames decode/send identically to Python protocol rules.
- [ ] Add malformed-frame tests.
  - Acceptance: BAD_FORMAT is returned for unknown fields, types, escapes, and duplicate fields.
- [ ] Run protocol benchmarks.
  - Acceptance: JSON/custom bytes and throughput are stored in `benchmarks/results/`.

## M4: Database, Authentication, REST, and Dashboard
- [ ] Implement `database/schema.sql` initialization.
  - Acceptance: tables, constraints, indexes, and foreign keys initialize on a clean DB.
- [ ] Implement database functions listed in the API contract.
  - Acceptance: unit tests cover register, token, history, sync, group create/join, and dedupe.
- [ ] Implement bcrypt registration/login.
  - Acceptance: password hashes are stored and plaintext is absent from DB/logging.
- [ ] Implement `api_routes.py`.
  - Acceptance: every listed REST endpoint validates auth and returns contract status codes.
- [ ] Implement `stats.py` and dashboard.
  - Acceptance: active connections, rates, and counters refresh from server metrics.
- [ ] Assemble README/PDF report inputs.
  - Acceptance: README sections and evidence tables are complete.

## Phase Definitions
| Phase | Finishes |
|---|---|
| Phase 0 Contract | Folder structure, schemas, protocols, API contract, setup, ownership, and task checklist |
| Phase 1 Components | Independent server modules, database/auth, REST routes, clients, codecs, and focused component tests |
| Phase 2 Integration | Login-to-WebSocket flow, private/group routing, ACK/dedupe, reconnect sync, dashboard, and end-to-end tests |
| Phase 3 Features | Registration across devices, persistent history, group chat, and graceful closed sockets |
| Phase 4 Benchmarks and Report | Protocol benchmarks, network tests, performance evidence, README/PDF assembly, and demo |
