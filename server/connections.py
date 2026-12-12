"""Track active WebSocket connections and send encoded messages."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import anyio

from . import config
from .dependencies import call_maybe_async, track_sent

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class ConnectionInfo:
    """Store metadata for one active WebSocket connection."""

    websocket: Any
    username: str
    codec: Any
    connected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ConnectionManager:
    """Manage a user's active connections, including multiple devices."""

    def __init__(self) -> None:
        self._connections: dict[str, set[ConnectionInfo]] = {}
        self._by_socket: dict[Any, ConnectionInfo] = {}

    def connect(self, username: str, websocket: Any, codec: Any) -> ConnectionInfo:
        """Register a socket without accepting the WebSocket handshake."""
        self.disconnect(websocket)
        connection = ConnectionInfo(websocket, username, codec)
        self._connections.setdefault(username, set()).add(connection)
        self._by_socket[websocket] = connection
        return connection

    def disconnect(self, websocket: Any) -> None:
        """Remove a socket from tracking without closing it; safe to call repeatedly."""
        connection = self._by_socket.pop(websocket, None)
        if connection is None:
            return

        user_connections = self._connections[connection.username]
        user_connections.discard(connection)
        if not user_connections:
            del self._connections[connection.username]

    def get_connections(self, username: str) -> list[ConnectionInfo]:
        """Return a copy of the active connection records for a user."""
        return list(self._connections.get(username, set()))

    def online_users(self) -> list[str]:
        """Return the usernames that currently have active connections."""
        return list(self._connections)

    def count(self) -> int:
        """Return the number of active sockets, not the number of users."""
        return len(self._by_socket)

    async def send_encoded(
        self, websocket: Any, encoded_text: str, message_count: int = 0
    ) -> None:
        """Write one encoded frame and record it only after a successful send."""
        try:
            connection = self._by_socket.get(websocket)
            if connection is None:
                with anyio.fail_after(config.SEND_TIMEOUT_SECONDS):
                    await websocket.send_text(encoded_text)
            else:
                async with connection.send_lock:
                    with anyio.fail_after(config.SEND_TIMEOUT_SECONDS):
                        await websocket.send_text(encoded_text)
        except TimeoutError:
            logger.warning("WebSocket send timed out; dropping the connection")
            self.disconnect(websocket)
            try:
                with anyio.fail_after(config.SEND_TIMEOUT_SECONDS):
                    await websocket.close(code=1011)
            except Exception:
                logger.exception("Could not close the timed-out WebSocket")
            raise
        try:
            track_sent(len(encoded_text.encode("utf-8")), message_count)
        except Exception:
            try:
                logger.exception("Could not record sent traffic")
            except Exception:
                pass

    async def notify_directory_changed(self) -> None:
        """Notify connected clients after a directory mutation commits."""
        await asyncio.gather(*(self.send_to_user(user, {"type": "directory_changed"})
                               for user in self.online_users()))

    async def send_to_user(
        self,
        username: str,
        message_obj: Any,
        message_count: int = 0,
        exclude: Any = None,
    ) -> int:
        """Send concurrently to devices so one slow socket cannot stall peers."""
        connections = [
            connection
            for connection in self.get_connections(username)
            if connection.websocket is not exclude
        ]

        async def send_one(connection: ConnectionInfo) -> bool:
            try:
                encoder = getattr(connection.codec, "encode", connection.codec)
                encoded = await call_maybe_async(encoder, message_obj)
                await self.send_encoded(
                    connection.websocket, encoded, message_count
                )
            except Exception:
                logger.exception("Failed to send message to user %s", username)
                self.disconnect(connection.websocket)
                return False
            return True

        results = await asyncio.gather(*(send_one(connection) for connection in connections))
        return sum(results)


manager = ConnectionManager()
