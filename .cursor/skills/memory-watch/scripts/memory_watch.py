#!/usr/bin/env python3
"""Say whether enough memory is free on this PC to start heavy work. Read-only: writes nothing, ends nothing.

  status   one reading, for a tick of a loop
  wait     read until enough has stayed free for several readings in a row, or until the timeout

Needs, for both:
  --ram-gb N      free RAM the job needs, with some room to spare (default 8)
  --commit-gb N   free commit it needs (default: the --ram-gb value). Windows only: RAM plus page file that programs
                  can still reserve. When it runs out, programs fail even though RAM looks free
  --max-cpu P     also ask for a CPU load of at most P percent, measured for one second
  --json          the same result as JSON

Exit 0: enough is free. Exit 2: wrong usage, or more RAM asked for than this PC has. Exit 3: not enough is free, or
wait timed out. Exit 5: can't tell. Any other exit is a failure and never means free. Windows and Linux; standard
library only.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import sys
import time
from typing import Optional, Sequence

GB = 2**30
FREE, NOT_FREE, UNKNOWN = "free", "not free", "can't tell"
EXIT = {FREE: 0, NOT_FREE: 3, UNKNOWN: 5}


def windows_memory() -> dict:
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (field, ctypes.c_ulonglong)
            for field in ("ram", "ram_free", "commit", "commit_free", "virtual", "virtual_free", "extended")
        ]

    status = Status()
    status.length = ctypes.sizeof(Status)
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status)):
        return {}
    return {"ram_total": status.ram / GB, "ram_free": status.ram_free / GB, "commit_free": status.commit_free / GB}


def linux_memory(text: str) -> dict:
    """From /proc/meminfo. No commit value: Linux enforces its commit limit only in strict overcommit mode."""
    kb = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        fields = rest.split()
        if fields and fields[0].isdigit():
            kb[name] = int(fields[0])
    if "MemTotal" not in kb or "MemAvailable" not in kb:
        return {}
    return {"ram_total": kb["MemTotal"] * 1024 / GB, "ram_free": kb["MemAvailable"] * 1024 / GB}


def windows_cpu() -> Optional[tuple]:
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    if not ctypes.WinDLL("kernel32").GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    return idle.value, kernel.value + user.value  # kernel time already includes idle time


def linux_cpu(text: str) -> Optional[tuple]:
    fields = text.split("\n", 1)[0].split()
    if len(fields) < 9 or fields[0] != "cpu":
        return None
    ticks = [int(value) for value in fields[1:9]]
    return ticks[3] + ticks[4], sum(ticks)  # idle and iowait; guest time is already part of user time


def slurp(path: str) -> str:
    with open(path, encoding="ascii", errors="replace") as handle:
        return handle.read()


def cpu_times() -> Optional[tuple]:
    if os.name == "nt":
        return windows_cpu()
    return linux_cpu(slurp("/proc/stat"))


def load(before: Optional[tuple], after: Optional[tuple]) -> Optional[float]:
    """Busy share in percent between two (idle, total) counters."""
    if before is None or after is None or after[1] <= before[1]:
        return None
    return min(100.0, max(0.0, 100.0 * (1 - (after[0] - before[0]) / (after[1] - before[1]))))


def read(cpu: bool = False) -> dict:
    """The current values. A value that can't be read is left out, so it can never count as free."""
    try:
        found = windows_memory() if os.name == "nt" else linux_memory(slurp("/proc/meminfo"))
        if cpu:
            before = cpu_times()
            time.sleep(1)
            busy = load(before, cpu_times())
            if busy is not None:
                found["cpu"] = busy
        return found
    except (OSError, ValueError):
        return {}


def judge(found: dict, ram: float, commit: Optional[float], max_cpu: Optional[float]) -> dict:
    """Compare a reading with the needs. One short value is enough for "not free", one missing for "can't tell"."""
    checks = [("RAM", "GB free", found.get("ram_free"), ram)]
    if commit is not None or "commit_free" in found:
        checks.append(("commit", "GB free", found.get("commit_free"), ram if commit is None else commit))
    if max_cpu is not None:
        checks.append(("CPU", "% busy", found.get("cpu"), max_cpu))
    rows = []
    for name, unit, value, limit in checks:
        ok = None if value is None else (value <= limit if name == "CPU" else value >= limit)
        rows.append({"name": name, "unit": unit, "value": None if value is None else round(value, 1),
                     "limit": limit, "ok": ok})
    results = [row["ok"] for row in rows]
    state = NOT_FREE if False in results else UNKNOWN if None in results else FREE
    return {"state": state, "checks": rows}


def wait(take, samples: int, interval: float, timeout: float) -> dict:
    """Free only after "samples" free readings in a row, the last one before the deadline.

    If the first reading can't tell, waiting won't help. A later one only starts the count again.
    """
    deadline = time.monotonic() + timeout
    streak, first = 0, True
    while True:
        result = take()
        late = time.monotonic() > deadline
        streak = streak + 1 if result["state"] == FREE else 0
        if streak >= samples and not late:
            return {**result, "readings_in_a_row": streak}
        if first and result["state"] == UNKNOWN:
            return result
        first = False
        if late or time.monotonic() + interval > deadline:
            state = NOT_FREE if result["state"] == FREE else result["state"]
            return {**result, "state": state, "timed_out": True, "readings_in_a_row": streak}
        time.sleep(interval)


def describe(result: dict) -> str:
    parts = [result["state"]]
    for row in result["checks"]:
        value = "unreadable" if row["value"] is None else f"{row['value']:g} {row['unit']}"
        parts.append(f"{row['name']} {value} ({'at most' if row['name'] == 'CPU' else 'need'} {row['limit']:g})")
    if result.get("timed_out"):
        parts.append(f"timed out with {result['readings_in_a_row']} free readings in a row")
    return " | ".join(parts)


def positive(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a number above 0")
    return value


def percent(text: str) -> float:
    value = positive(text)
    if value > 100:
        raise argparse.ArgumentTypeError("must be at most 100")
    return value


def count(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def parser() -> argparse.ArgumentParser:
    needs = argparse.ArgumentParser(add_help=False)
    needs.add_argument("--ram-gb", type=positive, default=8.0)
    needs.add_argument("--commit-gb", type=positive)
    needs.add_argument("--max-cpu", type=percent)
    needs.add_argument("--json", action="store_true")
    main_parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = main_parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", parents=[needs], help="one reading")
    waiting = actions.add_parser("wait", parents=[needs], help="read until enough stays free")
    waiting.add_argument("--samples", type=count, default=3, help="free readings in a row (default 3)")
    waiting.add_argument("--interval", type=positive, default=20.0, help="seconds between readings (default 20)")
    waiting.add_argument("--timeout", type=positive, default=1800.0, help="seconds (default 1800)")
    return main_parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parser().parse_args(argv)
    total = read().get("ram_total")
    if total is not None and args.ram_gb > total:
        print(f"error: this PC has {total:.1f} GB RAM, so {args.ram_gb:g} GB can never be free", file=sys.stderr)
        return 2

    def take() -> dict:
        return judge(read(args.max_cpu is not None), args.ram_gb, args.commit_gb, args.max_cpu)

    result = take() if args.action == "status" else wait(take, args.samples, args.interval, args.timeout)
    result["read_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    print(json.dumps(result) if args.json else describe(result))
    return EXIT[result["state"]]


if __name__ == "__main__":
    sys.exit(main())
