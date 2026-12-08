import pytest

from server import stats


def test_snapshot_starts_empty_with_contract_fields():
    """Proves an empty process returns the complete stats snapshot."""
    assert stats.snapshot() == {
        "active_connections": 0,
        "messages_sent": 0,
        "messages_received": 0,
        "messages_per_second": 0.0,
        "bytes_sent": 0,
        "bytes_received": 0,
        "bytes_per_second": 0.0,
    }


def test_rates_decay_after_the_recent_window(monkeypatch):
    """Proves rates use a recent window while cumulative totals remain."""
    now = [100.0]
    monkeypatch.setattr(stats.time, "monotonic", lambda: now[0])
    stats.record_sent(byte_count=40, message_count=2)
    stats.record_received(byte_count=10, message_count=1)

    recent = stats.snapshot()
    assert recent["messages_per_second"] == pytest.approx(0.3)
    assert recent["bytes_per_second"] == pytest.approx(5.0)

    now[0] += stats.WINDOW_SECONDS + 1
    decayed = stats.snapshot()
    assert decayed["messages_per_second"] == 0
    assert decayed["bytes_per_second"] == 0
    assert decayed["messages_sent"] == 2
    assert decayed["messages_received"] == 1
    assert decayed["bytes_sent"] == 40
    assert decayed["bytes_received"] == 10
