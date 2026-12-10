"""Additional-feature comparison numbers (M4): persistence on vs off, and
group fan-out cost at different group sizes.

Run from the project root (on the demo laptop, so the numbers are meaningful):

    python benchmarks/db_benchmark.py                 # defaults: 1000 messages
    python benchmarks/db_benchmark.py --messages 2000 --out benchmarks/results

What is measured (database layer only, single process, one clock):
  1. store_message() latency with persistence ON (SQLite file on disk) vs
     OFF (":memory:", same code path, no disk I/O).  Mean/median/p95/max in ms.
  2. get_messages_after() (offline-sync query) time for a user with N messages.
  3. Group fan-out, DB side: per group message, store it and look up the member
     list (the work the router does before pushing to each member), for group
     sizes 2, 5, 10, 20.

End-to-end numbers (round trip to ACK through the real server and WebSocket)
come from M3's performance.py; for "persistence off" start the server with
    CHAT_DB_PATH=:memory:   (Windows PowerShell: $env:CHAT_DB_PATH=":memory:")
Raw output is written as JSON + Markdown for M3's performance_results.md.
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import database as d  # noqa: E402
from database import authentication as auth  # noqa: E402

GROUP_SIZES = (2, 5, 10, 20)


def summarise(samples_s: list[float]) -> dict:
    ms = sorted(x * 1000 for x in samples_s)
    p95 = ms[min(len(ms) - 1, int(len(ms) * 0.95))]
    return {
        "n": len(ms),
        "mean_ms": round(statistics.fmean(ms), 4),
        "median_ms": round(statistics.median(ms), 4),
        "p95_ms": round(p95, 4),
        "max_ms": round(ms[-1], 4),
        "msgs_per_s": round(len(ms) / sum(samples_s), 1),
    }


def fresh_users(count: int, prefix: str):
    auth.BCRYPT_ROUNDS = 4  # speed only; irrelevant to what is measured
    return [auth.register(f"{prefix}{i}", "pw12") for i in range(count)]


def bench_store(n: int) -> list[float]:
    a, b = fresh_users(2, "store")
    times = []
    for i in range(n):
        t = time.perf_counter()
        d.store_message(str(uuid.uuid4()), a.id, b.id, None, f"message {i}")
        times.append(time.perf_counter() - t)
    return times


def bench_sync(n: int) -> float:
    b = d.get_user_by_username("store1")
    t = time.perf_counter()
    rows = d.get_messages_after(b.id, 0)
    elapsed = time.perf_counter() - t
    assert len(rows) == n
    return elapsed * 1000


def bench_group(size: int, n: int) -> list[float]:
    users = fresh_users(size, f"grp{size}_")
    g = d.create_group(f"bench{size}", users[0].id)
    for u in users[1:]:
        d.join_group(g.id, u.id)
    times = []
    for i in range(n):
        t = time.perf_counter()
        d.store_message(str(uuid.uuid4()), users[0].id, None, g.id, f"group message {i}")
        d.get_group_members(g.id)
        times.append(time.perf_counter() - t)
    return times


def run_mode(label: str, path: str, messages: int, group_messages: int) -> dict:
    d.configure(path)
    d.init_db()
    result = {"mode": label, "store": summarise(bench_store(messages))}
    result["sync_all_ms"] = round(bench_sync(messages), 3)
    result["group"] = {size: summarise(bench_group(size, group_messages)) for size in GROUP_SIZES}
    d.configure(None)
    return result


def to_markdown(results: list[dict], messages: int, group_messages: int) -> str:
    lines = [
        "# Database / group-chat comparison (M4)",
        "",
        f"- Machine: {platform.platform()}, Python {platform.python_version()}",
        f"- Messages per mode: {messages}; group messages per size: {group_messages}",
        "",
        "## Persistence ON (SQLite file) vs OFF (in-memory): store_message latency",
        "",
        "| Mode | mean ms | median ms | p95 ms | max ms | msgs/s | sync of all msgs ms |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        s = r["store"]
        lines.append(f"| {r['mode']} | {s['mean_ms']} | {s['median_ms']} | {s['p95_ms']} | "
                     f"{s['max_ms']} | {s['msgs_per_s']} | {r['sync_all_ms']} |")
    for r in results:
        lines += ["", f"## Group fan-out, DB side ({r['mode']}): store + member lookup per message", "",
                  "| Group size | mean ms | median ms | p95 ms | msgs/s |", "|---:|---:|---:|---:|---:|"]
        for size, s in r["group"].items():
            lines.append(f"| {size} | {s['mean_ms']} | {s['median_ms']} | {s['p95_ms']} | {s['msgs_per_s']} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--messages", type=int, default=1000)
    ap.add_argument("--group-messages", type=int, default=200)
    ap.add_argument("--out", default=None, help="directory for db_comparison.json/.md")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        results = [
            run_mode("persistence ON (file)", str(Path(tmp) / "bench.db"),
                     args.messages, args.group_messages),
            run_mode("persistence OFF (memory)", ":memory:",
                     args.messages, args.group_messages),
        ]
    md = to_markdown(results, args.messages, args.group_messages)
    print(md)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "db_comparison.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        (out / "db_comparison.md").write_text(md, encoding="utf-8")
        print(f"Saved to {out}/db_comparison.json and .md")


if __name__ == "__main__":
    main()
