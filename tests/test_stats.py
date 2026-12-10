"""Unit tests for server/stats.py (M4) using a fake clock."""
from server.stats import Stats


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_counters_and_contract_keys():
    clk = Clock()
    s = Stats(clock=clk)
    s.on_connect("json"); s.on_connect("custom")
    s.on_receive(100); s.on_send(40); s.on_send(60)
    snap = s.snapshot()
    for key in ("active_connections", "messages_sent", "messages_received",
                "messages_per_second", "bytes_sent", "bytes_received", "bytes_per_second"):
        assert key in snap
    assert snap["active_connections"] == 2
    assert (snap["messages_received"], snap["messages_sent"]) == (1, 2)
    assert (snap["bytes_received"], snap["bytes_sent"]) == (100, 100)
    assert snap["connections_by_proto"] == {"json": 1, "custom": 1}


def test_disconnect_never_goes_negative_and_peak_is_kept():
    s = Stats(clock=Clock())
    s.on_connect("json"); s.on_connect("json")
    s.on_disconnect("json"); s.on_disconnect("json"); s.on_disconnect("json")
    snap = s.snapshot()
    assert snap["active_connections"] == 0
    assert snap["peak_connections"] == 2
    assert snap["connections_by_proto"]["json"] == 0


def test_rates_use_sliding_window():
    clk = Clock()
    s = Stats(window_seconds=5, clock=clk)
    clk.t += 10                                  # uptime > window
    for _ in range(10):
        s.on_receive(50)
    snap = s.snapshot()
    assert snap["messages_per_second"] == 2.0    # 10 msgs / 5 s
    assert snap["bytes_per_second"] == 100.0
    clk.t += 6                                   # events fall out of the window
    snap = s.snapshot()
    assert snap["messages_per_second"] == 0
    assert snap["messages_received"] == 10       # totals unaffected


def test_reset_clears_everything():
    s = Stats(clock=Clock())
    s.on_connect("json"); s.on_receive(5)
    s.reset()
    snap = s.snapshot()
    assert snap["active_connections"] == 0 and snap["messages_received"] == 0
