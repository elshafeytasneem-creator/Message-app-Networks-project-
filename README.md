# Real-Time Messaging System

## Description
- A real-time client-server messaging web application for CSEN 503.
- Supports private chat, group chat, registration, login, reconnect sync, and message history.
- Uses FastAPI, WebSockets, SQLite, HTML, CSS, and JavaScript.

## Quick Start
- Open PowerShell in `<project-folder>`.
- Create and activate a virtual environment:
  - `py -m venv .venv`
  - `.\.venv\Scripts\Activate.ps1`
- Install dependencies: `python -m pip install -r requirements.txt`
- Configure host/port/ACK settings in `server/config.py` if needed.
- Run server: `python -m server.server`
- Open the printed LAN URL, for example `http://<laptop-ip>:8000/`.
- Register and log in, then open the app on multiple client devices.

The real server is the default. Add `?mock=1` to the page URL to use the
in-browser mock instead.

## Verification
- Run the automated suite: `python -m pytest`
- Start the real server in a temporary process/database and exercise REST,
  JSON/custom WebSockets, numbered delivery, reconnect sync, and stats:
  `python tools/smoke_test.py`
- Install Node.js to run the browser-codec parity and client-state tests; those
  tests are skipped when Node is unavailable.

## M1: Network, Transport, and Routing
**Owner: M1**
- Document the WebSocket connection and routing flow.
- Implement `server/config.py`, WebSocket management, and router dispatch.
- Implement ACK, dedupe, offline sync, and graceful socket closure.
- Implement the server entry point and network setup evidence.

## M2: Client Design and Reconnect
**Owner: M2**
- Build the mobile-friendly HTML/CSS interface.
- Implement `ws_client.js`, Protocol A/Protocol B selection, send, ACK, and sync handling.
- Implement reconnect backoff and pending-message resend behavior.
- Create and record the final in-class demo script.
- Report client-side network observations.

## M3: Protocols and Performance
**Owner: M3**
- Implement the Protocol A JSON codec in Python and JavaScript.
- Implement the Protocol B custom delimited-text codec in Python and JavaScript.
- Validate malformed frames and enforce envelope field rules.
- Build benchmarks and store result summaries in `benchmarks/results/`.

## M4: Database, Authentication, Features, and Dashboard
**Owner: M4**
- Implement SQLite schema and database functions.
- Implement bcrypt registration/login and random token storage.
- Implement REST routes in `api_routes.py`.
- Implement group creation, membership, and history endpoints.
- Implement `stats.py`, the metrics dashboard, and report assembly.

## Performance Evaluation
- Record Protocol A and Protocol B frame sizes.
- Record latency and throughput for private and group messaging.
- Record at least multiple simultaneous client observations.
- Include environment, laptop IP, client devices, and test counts.

## Team and Contributions
- M1 [name: Tasneem]:
- M2 [name:salma]:
- M3 [name: karim]:
- M4 [name: sarah]:
