"""Process-local traffic statistics for the server."""

import logging
import threading
import time
from collections import deque
from typing import Any


logger = logging.getLogger(__name__)
WINDOW_SECONDS = 10.0

_lock = threading.Lock()
_events: deque[tuple[float, int, int]] = deque()
_messages_sent = 0
_messages_received = 0
_bytes_sent = 0
_bytes_received = 0


def _valid_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _prune(now: float) -> None:
    cutoff = now - WINDOW_SECONDS
    while _events and _events[0][0] < cutoff:
        _events.popleft()


def _report_hook_failure() -> None:
    try:
        logger.exception("Statistics hook failed")
    except Exception:
        pass


def record_sent(byte_count: int, message_count: int = 0) -> None:
    """Record a successfully written encoded WebSocket text frame."""
    global _bytes_sent, _messages_sent
    if not _valid_count(byte_count) or not _valid_count(message_count):
        return
    try:
        now = time.monotonic()
        with _lock:
            _bytes_sent += byte_count
            _messages_sent += message_count
            _events.append((now, message_count, byte_count))
            _prune(now)
    except Exception:
        _report_hook_failure()


def record_received(byte_count: int = 0, message_count: int = 0) -> None:
    """Record received UTF-8 frame bytes and newly accepted messages."""
    global _bytes_received, _messages_received
    if not _valid_count(byte_count) or not _valid_count(message_count):
        return
    try:
        now = time.monotonic()
        with _lock:
            _bytes_received += byte_count
            _messages_received += message_count
            _events.append((now, message_count, byte_count))
            _prune(now)
    except Exception:
        _report_hook_failure()


def snapshot() -> dict[str, int | float]:
    now = time.monotonic()
    with _lock:
        _prune(now)
        recent_messages = sum(event[1] for event in _events)
        recent_bytes = sum(event[2] for event in _events)
        messages_sent = _messages_sent
        messages_received = _messages_received
        bytes_sent = _bytes_sent
        bytes_received = _bytes_received

    from .connections import manager

    return {
        "active_connections": manager.count(),
        "messages_sent": messages_sent,
        "messages_received": messages_received,
        "messages_per_second": (recent_messages / WINDOW_SECONDS),
        "bytes_sent": bytes_sent,
        "bytes_received": bytes_received,
        "bytes_per_second": (recent_bytes / WINDOW_SECONDS),
    }


def _reset_for_tests() -> None:
    global _messages_sent, _messages_received, _bytes_sent, _bytes_received
    with _lock:
        _events.clear()
        _messages_sent = 0
        _messages_received = 0
        _bytes_sent = 0
        _bytes_received = 0
