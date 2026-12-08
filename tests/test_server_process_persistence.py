import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
import uuid

import pytest
import websockets

from protocols import json_protocol

ROOT = Path(__file__).resolve().parent.parent


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_server(port, db_path):
    child_code = (
        "from server import config; "
        f"config.PORT = {port}; "
        "config.HOST = '127.0.0.1'; "
        "from server.server import app; "
        "import uvicorn; "
        f"uvicorn.run(app, host='127.0.0.1', port={port}, log_level='error')"
    )
    environment = os.environ.copy()
    environment["CHAT_DB_PATH"] = str(db_path)
    environment["BCRYPT_ROUNDS"] = "4"
    return subprocess.Popen(
        [sys.executable, "-c", child_code],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _stop_server(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _http_json(port, path, body=None):
    request = Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urlopen(request, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


def _wait_ready(process, port):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("server process exited before becoming ready")
        try:
            return _http_json(port, "/stats")
        except (URLError, TimeoutError, OSError):
            time.sleep(0.1)
    raise TimeoutError("server process did not become ready")


async def _receive(socket_client):
    while True:
        envelope = json_protocol.decode_text(
            await socket_client.recv(), "server_to_client"
        )
        assert envelope != "BAD_FORMAT"
        if envelope["type"] == "ping":
            await socket_client.send(json_protocol.encode_client({"type": "pong"}))
            continue
        return envelope


async def _send_accepted_message(port, alice_token):
    url = f"ws://127.0.0.1:{port}/ws?token={alice_token}&proto=json"
    msg_id = str(uuid.uuid4())
    async with websockets.connect(url, ping_interval=None) as alice:
        await alice.send(
            json_protocol.encode_client({"type": "sync", "last_seen_seq": 0})
        )
        assert (await _receive(alice))["type"] == "sync_batch"
        await alice.send(
            json_protocol.encode_client(
                {
                    "type": "msg",
                    "msg_id": msg_id,
                    "recipient": "bob",
                    "payload": "accepted before restart",
                }
            )
        )
        ack = await _receive(alice)
        assert ack == {"type": "ack", "msg_id": msg_id, "seq": 1}
    return msg_id


async def _sync_after_restart(port, bob_token):
    url = f"ws://127.0.0.1:{port}/ws?token={bob_token}&proto=json"
    async with websockets.connect(url, ping_interval=None) as bob:
        await bob.send(
            json_protocol.encode_client({"type": "sync", "last_seen_seq": 0})
        )
        return await _receive(bob)


def test_accepted_message_survives_real_server_process_restart(tmp_path):
    port = _free_port()
    db_path = tmp_path / "process-restart.sqlite"
    process = _start_server(port, db_path)
    try:
        _wait_ready(process, port)
        alice = _http_json(
            port,
            "/api/register",
            {"username": "alice", "password": "test-password"},
        )
        bob = _http_json(
            port,
            "/api/register",
            {"username": "bob", "password": "test-password"},
        )
        msg_id = asyncio.run(_send_accepted_message(port, alice["token"]))
    finally:
        _stop_server(process)

    restarted = _start_server(port, db_path)
    try:
        _wait_ready(restarted, port)
        batch = asyncio.run(_sync_after_restart(port, bob["token"]))
        assert batch["type"] == "sync_batch"
        assert batch["has_more"] is False
        assert len(batch["messages"]) == 1
        message = batch["messages"][0]
        assert message["type"] == "msg"
        assert message["msg_id"] == msg_id
        assert message["seq"] == 1
        assert message["sender"] == "alice"
        assert message["recipient"] == "bob"
        assert message["payload"] == "accepted before restart"
        assert message["created_at"]
    finally:
        _stop_server(restarted)
