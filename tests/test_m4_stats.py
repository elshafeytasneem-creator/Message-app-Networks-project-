import pytest

from server import stats


def test_snapshot_starts_empty_with_contract_fields():
    """Proves the canonical M4 snapshot includes contract and dashboard fields."""
    snapshot = stats.Stats().snapshot()
    assert {
        "active_connections": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "messages_per_second": 0.0,
        "bytes_sent": 0,
        "bytes_received": 0,
        "bytes_per_second": 0.0,
        "peak_connections": 0,
        "total_connections": 0,
        "connections_by_proto": {},
        "window_seconds": 5.0,
    }.items() <= snapshot.items()


def test_rates_decay_after_the_recent_window():
    """Proves rates use a recent window while cumulative totals remain."""
    now = [100.0]
    instance = stats.Stats(clock=lambda: now[0])
    instance.on_send(40)
    instance.on_receive(10)

    recent = instance.snapshot()
    assert recent["messages_per_second"] == pytest.approx(2.0)
    assert recent["bytes_per_second"] == pytest.approx(50.0)

    now[0] += 6
    decayed = instance.snapshot()
    assert decayed["messages_per_second"] == 0
    assert decayed["bytes_per_second"] == 0
    assert decayed["messages_sent"] == 1
    assert decayed["messages_received"] == 1
    assert decayed["bytes_sent"] == 40
    assert decayed["bytes_received"] == 10
