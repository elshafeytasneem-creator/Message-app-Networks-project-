# Real-Time Messaging System

## Description
- A real-time client-server messaging web application for CSEN 503.
- Supports private chat, group chat, registration, login, reconnect sync, and message history.
- Uses FastAPI, WebSockets, SQLite, HTML, CSS, and JavaScript.

## Quick Start
- Download location: `<project-folder>`
- Open terminal in: `<project-folder>`
- Install dependencies: `python -m pip install -r requirements.txt`
- Configure host/port/ACK settings in `server/config.py` if needed.
- Run server: `python -m uvicorn server.main:app --host 0.0.0.0 --port 8000`
- Open: `http://<laptop-ip>:8000/`
- Register and log in, then open the app on multiple client devices.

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
- M1 [name: ___]:
- M2 [name: ___]:
- M3 [name: ___]:
- M4 [name: ___]:
