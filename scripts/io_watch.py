"""Bounded I/O attribution from Linux procfs/cgroups; no arguments or file contents."""

import argparse
import datetime as dt
import json
import os
import time
from pathlib import Path


def counters(path: Path) -> dict[str, int]:
    return {
        key: int(value)
        for key, value in (line.split(":") for line in path.read_text().splitlines())
    }


def processes(proc: Path = Path("/proc")) -> dict[str, dict]:
    result = {}
    for directory in proc.glob("[0-9]*"):
        try:
            stat = (directory / "stat").read_text().rsplit(")", 1)[1].split()
            io = counters(directory / "io")
            row = {
                "pid": int(directory.name),
                "name": (directory / "comm").read_text().strip(),
                "state": stat[0],
                "read": io["read_bytes"],
                "write": io["write_bytes"],
            }
            group = (directory / "cgroup").read_text().splitlines()
            row["group"] = next((line[3:] for line in group if line.startswith("0::")), "")
            if row["state"] == "D":
                row["wait"] = (directory / "wchan").read_text().strip()
                try:
                    row["stack"] = [
                        line.split("] ", 1)[-1]
                        for line in (directory / "stack").read_text().splitlines()[:8]
                    ]
                except OSError:
                    row["stack"] = []
            result[directory.name + ":" + stat[19]] = row
        except (OSError, ValueError, IndexError):
            continue  # Processes can exit between procfs reads.
    return result


def groups(root: Path = Path("/sys/fs/cgroup")) -> dict[str, dict]:
    result = {}
    for path in root.rglob("io.stat"):
        try:
            read = write = 0
            for line in path.read_text().splitlines():
                fields = dict(item.split("=", 1) for item in line.split()[1:] if "=" in item)
                read += int(fields.get("rbytes", 0))
                write += int(fields.get("wbytes", 0))
            result[str(path.parent.relative_to(root))] = {"read": read, "write": write}
        except (OSError, ValueError):
            continue
    return result


def rates(current: dict, previous: dict, seconds: float) -> list[dict]:
    result = []
    for key, row in current.items():
        if key not in previous:
            continue  # Never report a new process's lifetime counters as an interval.
        read = max(0, row["read"] - previous[key]["read"])
        write = max(0, row["write"] - previous[key]["write"])
        if read or write:
            result.append(
                {
                    **{k: v for k, v in row.items() if k not in {"read", "write"}},
                    "identity": key,
                    "read_bps": round(read / seconds),
                    "write_bps": round(write / seconds),
                }
            )
    return sorted(result, key=lambda row: row["read_bps"] + row["write_bps"], reverse=True)[:8]


def snapshot() -> dict:
    disks = {}
    for path in Path("/sys/block").glob("*/stat"):
        if path.parent.name.startswith(("loop", "sr", "ram")):
            continue
        values = [int(value) for value in path.read_text().split()]
        disks[path.parent.name] = {
            "read_ios": values[0],
            "read_sectors": values[2],
            "read_ms": values[3],
            "write_ios": values[4],
            "write_sectors": values[6],
            "write_ms": values[7],
            "inflight": values[8],
            "busy_ms": values[9],
            "discard_ios": values[11] if len(values) >= 15 else 0,
            "discard_sectors": values[13] if len(values) >= 15 else 0,
            "discard_ms": values[14] if len(values) >= 15 else 0,
            "flush_ios": values[15] if len(values) >= 17 else 0,
            "flush_ms": values[16] if len(values) >= 17 else 0,
        }
    return {
        "at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "clock": time.monotonic(),
        "processes": processes(),
        "groups": groups(),
        "disks": disks,
        "io_pressure": Path("/proc/pressure/io").read_text().strip(),
        "memory_pressure": Path("/proc/pressure/memory").read_text().strip(),
    }


def report(current: dict, previous: dict) -> dict:
    seconds = current["clock"] - previous["clock"]
    disk_rows = {}
    for name, row in current["disks"].items():
        old = previous["disks"].get(name, row)
        reads = max(0, row["read_ios"] - old["read_ios"])
        writes = max(0, row["write_ios"] - old["write_ios"])
        flushes = max(0, row.get("flush_ios", 0) - old.get("flush_ios", 0))
        discards = max(0, row.get("discard_ios", 0) - old.get("discard_ios", 0))
        elapsed_ms = max(0, row["read_ms"] + row["write_ms"] - old["read_ms"] - old["write_ms"])
        disk_rows[name] = {
            "completed_reads": reads,
            "completed_writes": writes,
            "read_bps": round(max(0, row["read_sectors"] - old["read_sectors"]) * 512 / seconds),
            "write_bps": round(max(0, row["write_sectors"] - old["write_sectors"]) * 512 / seconds),
            "await_ms": round(elapsed_ms / (reads + writes), 2) if reads + writes else None,
            "inflight": row["inflight"],
            "completed_flushes": flushes,
            "completed_discards": discards,
            "discard_bps": round(
                max(0, row.get("discard_sectors", 0) - old.get("discard_sectors", 0))
                * 512
                / seconds
            ),
            "discard_await_ms": (
                round(
                    max(0, row.get("discard_ms", 0) - old.get("discard_ms", 0)) / discards,
                    2,
                )
                if discards
                else None
            ),
            "flush_await_ms": (
                round(max(0, row.get("flush_ms", 0) - old.get("flush_ms", 0)) / flushes, 2)
                if flushes
                else None
            ),
            "busy_percent": round(max(0, row["busy_ms"] - old["busy_ms"]) / seconds / 10, 2),
        }
    return {
        "at": current["at"],
        "seconds": round(seconds, 2),
        "top_process_io": rates(current["processes"], previous["processes"], seconds),
        "top_group_io": rates(current["groups"], previous["groups"], seconds),
        "blocked": [row for row in current["processes"].values() if row["state"] == "D"][:32],
        "disks": disk_rows,
        "io_pressure": current["io_pressure"],
        "memory_pressure": current["memory_pressure"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=float, default=15)
    args = parser.parse_args()
    if not 5 <= args.interval <= 300:
        parser.error("Interval must be between 5 and 300 seconds")
    os.umask(0o077)
    previous = snapshot()
    while True:
        time.sleep(args.interval)
        current = snapshot()
        print(json.dumps(report(current, previous), separators=(",", ":")), flush=True)
        previous = current


if __name__ == "__main__":
    main()
