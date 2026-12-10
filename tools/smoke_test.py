"""Start the real server and verify mixed-protocol delivery and reconnect sync."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import websockets

from protocols import custom_protocol, json_protocol

HTTP_URL = "http://127.0.0.1:8000"
WS_URL = "ws://127.0.0.1:8000/ws"


def _request(path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(
        HTTP_URL + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers=headers,
        method="POST" if body is not None else "GET",
    )
    with urlopen(request, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


def _wait_for_server(process):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("server process exited before becoming ready")
        try:
            return _request("/stats")
        except (URLError, TimeoutError, OSError):
            time.sleep(0.25)
    raise TimeoutError("server did not become ready within 30 seconds")


async def _receive(websocket, proto):
    codec = json_protocol if proto == "json" else custom_protocol
    while True:
        message = codec.decode_text(await websocket.recv(), "server_to_client")
        if message == "BAD_FORMAT":
            raise RuntimeError("server sent a malformed frame")
        if message["type"] == "ping":
            await websocket.send(codec.encode_client({"type": "pong"}))
            continue
        return message


async def _send(websocket, proto, envelope):
    codec = json_protocol if proto == "json" else custom_protocol
    await websocket.send(codec.encode_client(envelope))


async def _run_scenario():
    alice = _request(
        "/api/register",
        {"username": "smoke_alice", "password": "smoke-password"},
    )
    bob = _request(
        "/api/register",
        {"username": "smoke_bob", "password": "smoke-password"},
    )
    before = _request("/stats")
    received = []

    alice_url = f"{WS_URL}?token={alice['token']}&proto=json"
    bob_url = f"{WS_URL}?token={bob['token']}&proto=custom"
    async with websockets.connect(alice_url, ping_interval=None) as alice_socket:
        async with websockets.connect(bob_url, ping_interval=None) as bob_socket:
            await _send(alice_socket, "json", {"type": "sync", "last_seen_seq": 0})
            await _send(bob_socket, "custom", {"type": "sync", "last_seen_seq": 0})
            assert (await _receive(alice_socket, "json"))["type"] == "sync_batch"
            assert (await _receive(bob_socket, "custom"))["type"] == "sync_batch"

            for number in range(1, 6):
                msg_id = f"00000000-0000-4000-8000-{number:012d}"
                await _send(
                    alice_socket,
                    "json",
                    {
                        "type": "msg",
                        "msg_id": msg_id,
                        "recipient": "smoke_bob",
                        "payload": str(number),
                    },
                )
                ack = await _receive(alice_socket, "json")
                delivered = await _receive(bob_socket, "custom")
                assert ack["type"] == "ack" and ack["msg_id"] == msg_id
                assert delivered["msg_id"] == msg_id
                received.append(delivered["payload"])

            await bob_socket.close()
            for number in range(6, 11):
                msg_id = f"00000000-0000-4000-8000-{number:012d}"
                await _send(
                    alice_socket,
                    "json",
                    {
                        "type": "msg",
                        "msg_id": msg_id,
                        "recipient": "smoke_bob",
                        "payload": str(number),
                    },
                )
                ack = await _receive(alice_socket, "json")
                assert ack["type"] == "ack" and ack["msg_id"] == msg_id

            async with websockets.connect(bob_url, ping_interval=None) as bob_reconnected:
                await _send(
                    bob_reconnected,
                    "custom",
                    {"type": "sync", "last_seen_seq": 5},
                )
                batch = await _receive(bob_reconnected, "custom")
                assert batch["type"] == "sync_batch"
                assert batch["has_more"] is False
                assert [message["payload"] for message in batch["messages"]] == [
                    str(number) for number in range(6, 11)
                ]
                received.extend(message["payload"] for message in batch["messages"])

    assert received == [str(number) for number in range(1, 11)]
    assert len(received) == len(set(received))
    after = _request("/stats")
    if (
        after["messages_received"] <= before["messages_received"]
        or after["messages_sent"] <= before["messages_sent"]
    ):
        raise AssertionError("stats counters did not react to WebSocket traffic")


def main():
    with tempfile.TemporaryDirectory(prefix="message-app-smoke-") as temp_dir:
        environment = os.environ.copy()
        environment["CHAT_DB_PATH"] = str(Path(temp_dir) / "smoke.sqlite")
        environment["BCRYPT_ROUNDS"] = "4"
        process = subprocess.Popen(
            [sys.executable, "-m", "server.server"],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_server(process)
            asyncio.run(_run_scenario())
            print("PASS: real server, REST registration, mixed protocols, reconnect sync, and stats")
            return 0
        except Exception as exc:
            print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
            traceback.print_exc()
            return 1
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
