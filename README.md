# CSEN 503 — Real-Time Messaging System

A browser-based messaging application using a centralized FastAPI server, WebSocket communication over TCP, SQLite storage and two application-layer messaging protocols: JSON and Custom C1.

## Features

- Account registration and login using bcrypt password hashing and authentication tokens.
- Real-time private messaging and invitation-only group chats.
- Group owners can invite registered users; all members, including owners, can leave. Ownership transfers to the earliest remaining member when the owner leaves.
- Separate private and group conversation histories, with server-side membership checks.
- Persistent accounts, messages and group memberships across server restarts.
- Automatic reconnection, offline message recovery, application acknowledgments, retries and UUID-based deduplication.
- Support for Unicode, special characters and multiline messages.
- Mobile-friendly browser interface with a protocol selector and a live server monitoring dashboard.

## Architecture

Clients communicate with the centralized server through HTTP REST requests for account and group operations and persistent WebSocket connections for real-time messaging. Both use TCP/IP. The server authenticates connections, validates and routes messages, and stores accepted messages in SQLite before acknowledging them. Each connection uses its selected codec, allowing clients using different protocols to communicate.

## Installation and usage (macOS)

From the project root, run:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m server.server
```

- Chat: http://localhost:8000
- Monitoring dashboard: http://localhost:8000/dashboard
- To connect phones, join the same Wi-Fi network as the server, run `ipconfig getifaddr en0` on the Mac, and open `http://MAC_IP:8000` on each phone, replacing `MAC_IP` with the returned address. Allow incoming connections if prompted.
- Register or log in, select JSON or Custom C1, and open a private or group conversation.
- To create a group, enter registered usernames separated by commas. Use **Add Members** as the group owner or **Leave Group** as any member. Invited members can access existing group history.

## Restarting the server and persistent storage

Stop the server with Control+C. From the same project directory, run:

```sh
source .venv/bin/activate
python -m server.server
```

The default database is `chat.db`, created automatically. Keep the same database to preserve accounts, messages and memberships. A different database path can be selected using `CHAT_DB_PATH`. Back up the database before moving it, and do not commit databases or authentication tokens.

On reconnect, the client requests authorized stored history in batches and deduplicates messages by UUID. Full replay avoids skipping messages delivered out of database sequence order, at the cost of additional bandwidth. Pending outgoing messages are isolated by account and database identity.

## Application-layer protocols

| Property | JSON | Custom C1 |
|---|---|---|
| Format | JSON objects | Delimited text with escaping |
| Transport | WebSocket over TCP | WebSocket over TCP |
| Sample encoded message size | 112 bytes | 92 bytes |
| Mean encode/decode time | 4.0 µs | 8.9 µs |

Both protocols support the same messaging operations. C1 reduces formatting overhead for the measured sample, while JSON benefits from optimized parsing. The server selects the codec per connection.

## Performance measurements

Recorded private-message benchmarks used simulated clients on the local loopback interface, with 20 messages per client and 20,000 codec iterations per protocol. These measurements characterize the protocol comparison, not physical Wi-Fi or group-chat performance; they predate the final group membership and browser changes.

| Clients | JSON latency (ms) | C1 latency (ms) | JSON throughput (msg/s) | C1 throughput (msg/s) |
|---:|---:|---:|---:|---:|
| 2 | 3.33 | 4.04 | 184.7 | 186.2 |
| 5 | 5.41 | 9.40 | 470.5 | 469.6 |
| 10 | 10.54 | 13.35 | 898.6 | 897.0 |
| 25 | 75.98 | 75.61 | 1387.0 | 1183.2 |
| 50 | 246.82 | 262.15 | 1290.8 | 1138.0 |

Both protocols delivered all 1,840 expected unique messages in their respective trials. C1's sample was 17.86% smaller; JSON generally achieved lower latency and higher throughput.

To reproduce the benchmark, stop any existing server and start a dedicated instance:

```sh
CHAT_DB_PATH=benchmark_final.db python -m server.server
```

In a second terminal, activate the virtual environment and run:

```sh
python benchmarks/performance.py
```

Results are available in `benchmarks/results/`.

## Project structure

| Path | Purpose |
|---|---|
| `server/` | FastAPI, REST endpoints, WebSocket connections, routing and statistics |
| `client/` | Browser interface, client connection logic, codecs and dashboard |
| `protocols/` | Python JSON and C1 codecs and message validation |
| `database/` | SQLite schema, authentication, history and group membership |
| `benchmarks/` | Protocol benchmark and recorded results |
| `tools/` | Smoke test utility |
| `docs/` | Network setup, protocol specification, API contract and database documentation |
| `requirements.txt` | Python dependencies |
| `Report.pdf` | Project design and performance report |

## Limitations

- The centralized server must be available for real-time communication.
- Local HTTP and WebSocket traffic is not encrypted by TLS.
- Full history replay and group fan-out increase resource usage as history and membership grow.

## Team Members and Contributions

| Member | Full name | Student ID | Responsibility |
|---|---|---|---|
| Member 1 | Tasneem Mohammed Elshafey | 64-27851 | Server and Networking |
| Member 2 | Salma Ali Mohamed Ali Khalil | 64-8672 | Client and UX |
| Member 3 | Karim Sherif Adel Mohsen | 64-25009 | Protocols and Performance |
| Member 4 | Sarah Hany Hussien | 64-13021 | Database, REST API and Monitoring |
