"""Live server metrics for monitoring and the dashboard.

Owner: M4.   Hooks are called by M1's WebSocket layer / router.

What is counted
---------------
* ``messages_received`` / ``bytes_received``: WebSocket text frames the server
  RECEIVED from clients (any type: msg, ack-less pings, sync, ...).
* ``messages_sent`` / ``bytes_sent``: frames the server SENT to clients.  A group
  message fanned out to 3 online members counts as 3 sent frames.
* Bytes are the UTF-8 length of the frame text, i.e. ``len(frame.encode())``.
* ``messages_per_second`` and ``bytes_per_second`` are totals (received + sent)
  averaged over a sliding window (default 5 s).

Hook usage (M1)::

    from server import stats
    stats.on_connect(proto)            # after the WebSocket is accepted/authenticated
    stats.on_disconnect(proto)         # in the ``finally`` of the socket handler
    stats.on_receive(len(frame.encode()))   # for every inbound frame
    stats.on_send(len(frame.encode()))      # for every outbound frame

All functions are thread-safe and never raise.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Optional


class Stats:
    def __init__(self, window_seconds: float = 5.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._window = float(window_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self.reset()

    # -- lifecycle ---------------------------------------------------------
    def reset(self) -> None:
        with self._lock:
            self._started = self._clock()
            self._active = 0
            self._peak = 0
            self._total_connections = 0
            self._by_proto: dict[str, int] = {}
            self._msgs_in = self._msgs_out = 0
            self._bytes_in = self._bytes_out = 0
            self._events: deque = deque()  # (timestamp, messages, bytes)

    # -- hooks -------------------------------------------------------------
    def on_connect(self, proto: Optional[str] = None) -> None:
        with self._lock:
            self._active += 1
            self._total_connections += 1
            self._peak = max(self._peak, self._active)
            if proto:
                self._by_proto[proto] = self._by_proto.get(proto, 0) + 1

    def on_disconnect(self, proto: Optional[str] = None) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)
            if proto and self._by_proto.get(proto, 0) > 0:
                self._by_proto[proto] -= 1

    def on_receive(self, nbytes: int = 0) -> None:
        with self._lock:
            self._msgs_in += 1
            self._bytes_in += max(0, int(nbytes))
            self._record(max(0, int(nbytes)))

    def on_send(self, nbytes: int = 0) -> None:
        with self._lock:
            self._msgs_out += 1
            self._bytes_out += max(0, int(nbytes))
            self._record(max(0, int(nbytes)))

    # -- internals (lock held) --------------------------------------------
    def _record(self, nbytes: int) -> None:
        now = self._clock()
        self._events.append((now, 1, nbytes))
        self._prune(now)

    def _prune(self, now: float) -> None:
        cutoff = now - self._window
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

    # -- read side ---------------------------------------------------------
    def snapshot(self) -> dict:
        """Current metrics.  Keys marked * are the contract (docs/api_contract.md);
        the rest are extras for the dashboard."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            uptime = max(0.0, now - self._started)
            span = max(1.0, min(self._window, uptime))  # avoid inflating early rates
            msgs = sum(e[1] for e in self._events)
            nbytes = sum(e[2] for e in self._events)
            return {
                "active_connections": self._active,                   # *
                "messages_sent": self._msgs_out,                      # *
                "messages_received": self._msgs_in,                   # *
                "messages_per_second": round(msgs / span, 2),         # *
                "bytes_sent": self._bytes_out,                        # *
                "bytes_received": self._bytes_in,                      # *
                "bytes_per_second": round(nbytes / span, 2),          # *
                "peak_connections": self._peak,
                "total_connections": self._total_connections,
                "connections_by_proto": dict(self._by_proto),
                "uptime_seconds": round(uptime, 1),
                "window_seconds": self._window,
            }


# Module-level singleton + functions, so M1 can simply ``from server import stats``.
_default = Stats()


def on_connect(proto: Optional[str] = None) -> None:
    _default.on_connect(proto)


def on_disconnect(proto: Optional[str] = None) -> None:
    _default.on_disconnect(proto)


def on_receive(nbytes: int = 0) -> None:
    _default.on_receive(nbytes)


def on_send(nbytes: int = 0) -> None:
    _default.on_send(nbytes)


def snapshot() -> dict:
    return _default.snapshot()


def reset() -> None:
    _default.reset()

record_received = on_receive
record_sent = on_send
