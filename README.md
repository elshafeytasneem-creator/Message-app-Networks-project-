# CSEN 503 — Real-time messaging
FastAPI / WebSocket TCP server, SQLite persistence, browser JavaScript client. JSON and custom C1 application protocols. Registration, private/group messaging, history, ACK/retry and automatic directory updates.

## macOS setup
From the extracted project folder:
```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m server.server
```
Open http://localhost:8000 and http://localhost:8000/dashboard. Register separate accounts. For phones on the same Wi-Fi, use `ipconfig getifaddr en0` and open `http://MAC_IP:8000`. Allow incoming connections if prompted.

## Verification
The original pytest suite was not fully passed and is excluded from this submission. With port 8000 free and the server stopped, `python tools/smoke_test.py` is an optional check; it starts its own server and temporary database. To reproduce the protocol benchmark, start the server with `CHAT_DB_PATH=benchmark_final.db python -m server.server` and run `python benchmarks/performance.py` in a second terminal. Final measured results are in `benchmarks/results/`.

## Persistence
The database is created automatically. Stop the server before removing a test database. A new database gets a new identity; browser outboxes are isolated by identity and account. Accepted messages are replayed from the server, deduplicated by ID. Full replay trades bandwidth for safe recovery; live sequence numbers are not safe replay checkpoints because delivery can be out of order. Old unscoped browser caches are intentionally ignored.

## Submission
Declare registration/persistence and group chat. Include report.pdf and the README in the repository. Performance results are included; complete the remaining device tests before submission. See docs/project_correction_checklist.md.

## Report and demonstration
`report.pdf` is the final three-page design and performance report. Use the protocol selector in the chat interface to switch between JSON and Custom C1. The dashboard is available at `/dashboard`. The selected additional features are registration/persistent storage and group chat. The included benchmark is a loopback measurement, not a phone-network measurement.

Before the grading appointment, verify all four phones on the actual network, including airplane-mode recovery, group delivery, special characters, and persistence after restarting the server. Keep the report and README in the GitHub repository and ensure each member contributes their own work.

Groups are invitation-only. Create a group and enter registered usernames separated by commas; only its current owner can use Add Members. Existing memberships are preserved on database upgrade, but legacy groups have no recorded creator and cannot invite additional members. If a member leaves a legacy group and others remain, ownership is assigned to the earliest remaining member. Invited members can read existing group history.

Members can select **Leave Group** in a group chat. Membership is removed persistently; only the current owner can invite them back. Creators can also leave; ownership passes to the earliest remaining membership. Empty groups become inaccessible and their IDs are retained to prevent stale messages reaching a new group.

## Final browser release
All group members, including owners, have Leave Group. Missing group controls are created defensively; versioned frontend assets avoid stale HTML/JavaScript mismatches. The owner confirmed the reported UI issue was resolved. Full four-phone regression testing remains outstanding.

## Restart and database reuse
Stop with Control+C. From the same project directory activate `.venv` and run `python -m server.server` again. The default database is `chat.db`. To upgrade from an older folder, stop its server and copy the database into this folder (or set `CHAT_DB_PATH` to its existing absolute path). Back up the database first. Do not commit databases or tokens.

## Benchmark provenance
The included measurements were collected before the invitation/leave/UI changes, using private messages on loopback. They were not rerun for this release.

## Team Members and Contributions

| Member | Full name | Student ID | Responsibility |
|---|---|---|---|
| Member 1 | [Tasneem Mohammed Elshafey] | [64-27851] | Server and Networking |
| Member 2 | [Salma Ali Mohamed Ali Khalil] | [64-8672] | Client and UX |
| Member 3 | [Karim Sherif Adel Mohsen] | [64-25009] | Protocols and Performance |
| Member 4 | [Sarah Hany Hussien] | [64-13021] | Database, REST API and Monitoring |
