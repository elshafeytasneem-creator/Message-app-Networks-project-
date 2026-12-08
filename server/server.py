from pathlib import Path
import asyncio
import logging
import socket

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from . import config
from .config import HOST, PORT
from .connections import ConnectionInfo, manager
from .dependencies import (
    call_maybe_async,
    encode_json,
    get_codec,
    snapshot,
    track_received,
    validate_token,
)
from .message_router import handle_message


logger = logging.getLogger(__name__)


# Resolve the client directory relative to this file, not the current directory.
BASE_DIR = Path(__file__).resolve().parent.parent
CLIENT_DIR = BASE_DIR / "client"

app = FastAPI()

# M4 API router: contract paths use /api; confirm router export and prefix ownership with M4.
# from .api_routes import router
# app.include_router(router, prefix="/api")


@app.get("/stats")
async def stats_endpoint() -> dict[str, int | float]:
    """Return the contract stats snapshot."""
    stats = await call_maybe_async(snapshot)
    expected_fields = (
        "active_connections",
        "messages_sent",
        "messages_received",
        "messages_per_second",
        "bytes_sent",
        "bytes_received",
        "bytes_per_second",
    )
    if not isinstance(stats, dict) or not all(key in stats for key in expected_fields):
        raise TypeError("stats.snapshot() must return the contract StatsSnapshot fields")
    return {key: stats[key] for key in expected_fields}


async def _ping_connection(
    websocket: WebSocket, info: ConnectionInfo, pong_event: asyncio.Event
) -> None:
    """Send keepalives and close connections that do not answer."""
    try:
        while True:
            await asyncio.sleep(config.PING_INTERVAL)
            pong_event.clear()
            encoded = await call_maybe_async(info.codec.encode, {"type": "ping"})
            await manager.send_encoded(websocket, encoded)
            await asyncio.wait_for(pong_event.wait(), config.PONG_TIMEOUT)
    except asyncio.TimeoutError:
        logger.warning("Ping timed out for username=%s", info.username)
        try:
            await websocket.close(code=4408)
        except Exception:
            logger.exception("Failed to close timed-out connection for username=%s", info.username)
    except asyncio.CancelledError:
        raise
    except WebSocketDisconnect:
        logger.info("Ping stopped after disconnect for username=%s", info.username)
    except Exception:
        logger.exception("Ping failed for username=%s", info.username)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Authenticate and manage one WebSocket connection."""
    await websocket.accept()
    username = None
    ping_task: asyncio.Task[None] | None = None
    try:
        proto = websocket.query_params.get("proto")
        codec = get_codec(proto)
        if codec is None:
            logger.warning("Unknown WebSocket protocol: %s", proto)
            message = await call_maybe_async(
                encode_json,
                {"type": "error", "code": "UNKNOWN_PROTO", "detail": "Unknown protocol"},
            )
            await manager.send_encoded(websocket, message)
            await websocket.close(code=1008)
            return

        token = websocket.query_params.get("token")
        user = await call_maybe_async(validate_token, token or "")
        username = getattr(user, "username", None)
        if not isinstance(username, str) or not username:
            logger.warning("WebSocket authentication failed for token")
            message = await call_maybe_async(
                codec.encode,
                {"type": "error", "code": "UNAUTHORIZED", "detail": "Invalid token"},
            )
            await manager.send_encoded(websocket, message)
            await websocket.close(code=1008)
            return

        username = username.lower()
        info = manager.connect(username, websocket, codec)
        pong_event = asyncio.Event()
        ping_task = asyncio.create_task(_ping_connection(websocket, info, pong_event))
        logger.info("WebSocket connected for username=%s", username)

        while True:
            try:
                frame = await websocket.receive_text()
                track_received(byte_count=len(frame.encode("utf-8")))
                message = await call_maybe_async(codec.decode, frame)
                if message == "BAD_FORMAT":
                    await handle_message(info, None)
                    continue
                if message.get("type") == "pong":
                    pong_event.set()
                    continue
                await handle_message(info, message)
            except WebSocketDisconnect:
                raise
            except Exception:
                logger.exception("Invalid WebSocket frame for username=%s", username)
                try:
                    encoded = await call_maybe_async(
                        codec.encode,
                        {
                            "type": "error",
                            "code": "BAD_FORMAT",
                            "detail": "Malformed frame",
                        },
                    )
                    await manager.send_encoded(websocket, encoded)
                except Exception:
                    logger.exception("Failed to send frame error for username=%s", username)
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected for username=%s", username or "<unknown>")
    finally:
        if ping_task is not None:
            ping_task.cancel()
            try:
                await ping_task
            except asyncio.CancelledError:
                pass
        manager.disconnect(websocket)
        if username is not None:
            logger.info("WebSocket connection cleaned up for username=%s", username)
        try:
            await websocket.close()
        except Exception:
            logger.exception("Failed to close WebSocket for username=%s", username or "<unknown>")

# Keep this catch-all static mount last so it does not shadow API or WebSocket routes.
app.mount("/", StaticFiles(directory=CLIENT_DIR, html=True), name="client")


def local_ip():
    """Return the LAN IP selected for outbound traffic, or loopback if unavailable."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logger.info("Local URL: http://127.0.0.1:%s", PORT)
    logger.info("LAN URL: http://%s:%s", local_ip(), PORT)
    logger.info("Dashboard URL: http://%s:%s/dashboard.html", local_ip(), PORT)
    uvicorn.run(app, host=HOST, port=PORT)
