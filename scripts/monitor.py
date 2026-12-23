#!/usr/bin/env python3
"""Low-overhead host and Marzban monitoring with transition-based alerts.

This file intentionally uses only the Python standard library so it can run as a
short-lived systemd oneshot on small hosts.  Marzban remains the source of truth
for user status, quota, expiry and traffic counters.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import math
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

GIB = 1024**3


def human_bytes(value: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if abs(value) < 1024 or unit == "PiB":
            return f"{value:,.0f} B" if unit == "B" else f"{value:,.2f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def utc_label(timestamp: float) -> str:
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).strftime(  # noqa: UP017
        "%Y-%m-%d %H:%M UTC"
    )


def human_duration(seconds: float) -> str:
    remaining = max(0, int(seconds))
    parts = []
    for divisor, unit in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        amount, remaining = divmod(remaining, divisor)
        if amount:
            parts.append(f"{amount:,} {unit}{'s' if amount != 1 else ''}")
    return " ".join(parts) or "0 seconds"


def quota_details(used: int, limit: int) -> str:
    total = human_bytes(limit) if limit else "Unlimited"
    left = human_bytes(max(0, limit - used)) if limit else "Unlimited"
    return f"Used: {human_bytes(used)}; allowance: {total}; remaining: {left}"


def utc_now() -> dt.datetime:
    # datetime.UTC is unavailable on the host's supported Python 3.10.
    return dt.datetime.now(dt.timezone.utc)  # noqa: UP017


def parse_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip("\"'")
    return result


def private_file(path: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"{path} must not be a symlink")
    stat = path.stat()
    if os.geteuid() == 0 and (stat.st_uid != 0 or stat.st_mode & 0o077):
        raise ValueError(f"{path} must be root-owned and mode 0600")


def load_config(path: Path) -> dict[str, Any]:
    private_file(path)
    supplied = json.loads(path.read_text())
    if not isinstance(supplied, dict):
        raise ValueError("monitor configuration must be an object")
    defaults: dict[str, Any] = {
        "gemini_status_file": "",
        "gemini_status_max_age_seconds": 10800,
        "state_file": "/var/lib/keyholder-monitor/state.json",
        "secrets_file": "/etc/keyholder/monitor.env",
        "marzban_db": "/var/lib/marzban/db.sqlite3",
        "marzban_mysql_config": "",
        "backup_dir": "/var/backups/keyholder",
        "containers": [],
        "systemd_units": [],
        "systemd_failed_units": [],
        "required_user_count": 1,
        "http_checks": [],
        "tcp_checks": [],
        "certificate_checks": [],
        "proxy_status_file": "",
        "proxy_status_max_age_seconds": 420,
        "remote_hosts": [],
        "disk_warning_percent": 80,
        "disk_critical_percent": 90,
        "inode_warning_percent": 85,
        "inode_critical_percent": 95,
        "memory_available_warning_mib": 120,
        "swap_warning_percent": 75,
        "load_warning_per_cpu": 1.5,
        "backup_max_age_hours": 26,
        "offsite_backup_status_file": "",
        "offsite_backup_max_age_hours": 24,
        "storage_status_file": "",
        "storage_status_max_age_hours": 26,
        "expiry_warning_days": [7, 3, 1],
        "quota_warning_percent": [80, 95],
        "terminal_reminder_hours": 24,
        "terminal_silence_hours": 72,
        "traffic_min_gib": 1,
        "traffic_rate_gib_per_hour": 20,
        "traffic_baseline_multiplier": 3,
    }
    unknown = supplied.keys() - defaults.keys()
    if unknown:
        raise ValueError("unknown monitor configuration fields: " + ", ".join(sorted(unknown)))
    defaults.update(supplied)
    return defaults


def read_meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in path.read_text().splitlines():
        key, value = line.split(":", 1)
        values[key] = int(value.strip().split()[0]) * 1024
    return values


def container_alerts(items: list[dict[str, Any]]) -> dict[str, str]:
    alerts: dict[str, str] = {}
    for item in items:
        name = str(item["name"])
        result = subprocess.run(
            ["docker", "inspect", name], capture_output=True, timeout=10, check=False
        )
        if result.returncode:
            alerts[f"container:{name}"] = f"Container {name} cannot be inspected"
            continue
        state = json.loads(result.stdout)[0]["State"]
        if not state.get("Running"):
            alerts[f"container:{name}"] = f"Container {name} is not running"
            continue
        health = (state.get("Health") or {}).get("Status")
        if item.get("require_health") and health != "healthy":
            alerts[f"container:{name}"] = f"Container {name} health is {health or 'missing'}"
    return alerts


def systemd_alerts(units: list[str]) -> dict[str, str]:
    alerts: dict[str, str] = {}
    for unit in units:
        result = subprocess.run(
            ["systemctl", "is-active", unit], capture_output=True, timeout=5, check=False
        )
        state = result.stdout.decode(errors="replace").strip() or "unknown"
        if result.returncode or state != "active":
            alerts[f"systemd:{unit}"] = f"Systemd unit {unit} is {state}"
    return alerts


def failed_job_alerts(units: list[str]) -> dict[str, str]:
    """Completed oneshot jobs may be inactive; only missing/failed jobs alert."""
    alerts = {}
    for unit in units:
        result = subprocess.run(
            ["systemctl", "show", unit, "--property=LoadState,Result"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        values = dict(
            line.split("=", 1) for line in result.stdout.decode().splitlines() if "=" in line
        )
        if (
            result.returncode
            or values.get("LoadState") != "loaded"
            or values.get("Result") != "success"
        ):
            alerts[f"systemd:{unit}"] = f"Scheduled job {unit} is missing or failed"
    return alerts


def connection_tracking() -> dict[str, int]:
    try:
        base = Path("/proc/sys/net/netfilter")
        return {
            "conntrack_entries": int((base / "nf_conntrack_count").read_text()),
            "conntrack_limit": int((base / "nf_conntrack_max").read_text()),
        }
    except (OSError, ValueError):
        return {}


def system_metrics() -> dict[str, Any]:
    memory = read_meminfo()
    disk = shutil.disk_usage("/")
    fs = os.statvfs("/")
    cpu = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    network = {"received_bytes": 0, "sent_bytes": 0}
    for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
        interface, values = line.split(":", 1)
        if interface.strip() == "lo" or interface.strip().startswith(("veth", "docker", "br-")):
            continue
        fields = values.split()
        network["received_bytes"] += int(fields[0])
        network["sent_bytes"] += int(fields[8])
    return {
        "memory_total_mib": round(memory.get("MemTotal", 0) / 1024**2, 1),
        "memory_available_mib": round(memory.get("MemAvailable", 0) / 1024**2, 1),
        "swap_used_mib": round(
            (memory.get("SwapTotal", 0) - memory.get("SwapFree", 0)) / 1024**2, 1
        ),
        "swap_total_mib": round(memory.get("SwapTotal", 0) / 1024**2, 1),
        "disk_used_gib": round(disk.used / GIB, 2),
        "disk_total_gib": round(disk.total / GIB, 2),
        "disk_free_gib": round(disk.free / GIB, 2),
        "inode_used_percent": round(100 * (fs.f_files - fs.f_ffree) / fs.f_files, 1)
        if fs.f_files
        else None,
        "cpus": os.cpu_count() or 1,
        "load_1_5_15": list(os.getloadavg()),
        "uptime_seconds": int(float(Path("/proc/uptime").read_text().split()[0])),
        "cpu_total_ticks": sum(cpu),
        "cpu_idle_ticks": cpu[3] + cpu[4],
        **network,
        **connection_tracking(),
    }


def pressure_avg10(resource: str, scope: str) -> float | None:
    try:
        for line in Path(f"/proc/pressure/{resource}").read_text().splitlines():
            if line.startswith(f"{scope} avg10="):
                return float(line.split()[1].split("=")[1])
    except (OSError, ValueError):
        return None
    return None


def load_alert(load: float, cpu_count: int) -> str:
    io = pressure_avg10("io", "full")
    cpu = pressure_avg10("cpu", "some")
    causes = []
    if io is not None and io >= 10:
        causes.append(f"I/O stalls ({io:.0f}% full pressure)")
    if cpu is not None and cpu >= 20:
        causes.append(f"CPU contention ({cpu:.0f}% runnable-task pressure)")
    detail = "; ".join(causes) if causes else "cause unclear in the last 10 seconds"
    return f"One-minute load is {load:.2f} across {cpu_count} CPUs — {detail}"


def resource_alerts(config: dict[str, Any]) -> dict[str, str]:
    alerts: dict[str, str] = {}
    disk = shutil.disk_usage("/")
    disk_percent = 100 * disk.used / disk.total
    if disk_percent >= float(config["disk_critical_percent"]):
        alerts["disk:critical"] = (
            f"Root disk is {disk_percent:.1f}% full; "
            f"{human_bytes(disk.free)} free of {human_bytes(disk.total)}"
        )
    elif disk_percent >= float(config["disk_warning_percent"]):
        alerts["disk:warning"] = (
            f"Root disk is {disk_percent:.1f}% full; "
            f"{human_bytes(disk.free)} free of {human_bytes(disk.total)}"
        )

    filesystem = os.statvfs("/")
    if filesystem.f_files:
        inode_percent = 100 * (filesystem.f_files - filesystem.f_ffree) / filesystem.f_files
        if inode_percent >= float(config["inode_critical_percent"]):
            alerts["inode:critical"] = (
                f"Root filesystem file slots (inodes) are {inode_percent:.1f}% used"
            )
        elif inode_percent >= float(config["inode_warning_percent"]):
            alerts["inode:warning"] = (
                f"Root filesystem file slots (inodes) are {inode_percent:.1f}% used"
            )

    memory = read_meminfo()
    available_mib = memory.get("MemAvailable", 0) / 1024**2
    if available_mib < float(config["memory_available_warning_mib"]):
        alerts["memory:available"] = f"Available memory is {available_mib:.0f} MiB"
    swap_total = memory.get("SwapTotal", 0)
    if swap_total:
        swap_percent = 100 * (swap_total - memory.get("SwapFree", 0)) / swap_total
        if swap_percent >= float(config["swap_warning_percent"]):
            alerts["swap:used"] = (
                f"Swap usage is {swap_percent:.1f}%; "
                f"{human_bytes(swap_total - memory.get('SwapFree', 0))} "
                f"of {human_bytes(swap_total)}"
            )

    cpu_count = os.cpu_count() or 1
    load = os.getloadavg()[0]
    if load >= float(config["load_warning_per_cpu"]) * cpu_count:
        alerts["cpu:load"] = load_alert(load, cpu_count)
    tracking = connection_tracking()
    if tracking.get("conntrack_limit", 0):
        percent = 100 * tracking["conntrack_entries"] / tracking["conntrack_limit"]
        if percent >= 90:
            alerts["conntrack:critical"] = (
                f"Connection tracking table is {percent:.1f}% full; "
                f"{tracking['conntrack_entries']:,} of {tracking['conntrack_limit']:,} entries"
            )
        elif percent >= 75:
            alerts["conntrack:warning"] = (
                f"Connection tracking table is {percent:.1f}% full; "
                f"{tracking['conntrack_entries']:,} of {tracking['conntrack_limit']:,} entries"
            )
    return alerts


def network_alerts(config: dict[str, Any]) -> dict[str, str]:
    alerts: dict[str, str] = {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for item in config["http_checks"]:
        name = str(item["name"])
        request = urllib.request.Request(
            str(item["url"]), headers={"User-Agent": "keyholder-monitor/1"}
        )
        try:
            with opener.open(request, timeout=float(item.get("timeout", 8))) as response:
                expected = int(item.get("status", 200))
                if response.status != expected:
                    raise ValueError(f"HTTP {response.status}, expected {expected}")
                marker = item.get("contains")
                if marker and str(marker).encode() not in response.read(65536):
                    raise ValueError("expected response marker is missing")
        except Exception as error:
            alerts[f"http:{name}"] = f"Web check {name} failed: " + (
                "request timed out"
                if isinstance(error, TimeoutError)
                else "unexpected response"
                if isinstance(error, ValueError)
                else f"server returned HTTP {error.code}"
                if isinstance(error, urllib.error.HTTPError)
                else "connection, DNS or TLS failure"
            )
    for item in config["tcp_checks"]:
        name = str(item["name"])
        try:
            with socket.create_connection(
                (str(item["host"]), int(item["port"])), float(item.get("timeout", 3))
            ):
                pass
        except OSError:
            alerts[f"tcp:{name}"] = f"TCP check {name} failed"
    return alerts


def certificate_alerts(items: list[dict[str, str]]) -> dict[str, str]:
    alerts = {}
    for item in items:
        name = item["name"]
        for days, severity in [(2, "critical"), (14, "warning")]:
            try:
                result = subprocess.run(
                    [
                        "openssl",
                        "x509",
                        "-in",
                        item["path"],
                        "-noout",
                        "-checkend",
                        str(days * 86400),
                    ],
                    capture_output=True,
                    timeout=3,
                    check=False,
                )
                if result.returncode:
                    alerts[f"tls:{name}:{severity}"] = (
                        f"{name}: certificate unreadable or expires within {days} days"
                    )
                    break
            except (OSError, subprocess.SubprocessError):
                alerts[f"tls:{name}:critical"] = f"{name}: certificate inspection failed"
                break
    return alerts


def proxy_alerts(config: dict[str, Any], now: float) -> dict[str, str]:
    filename = config.get("proxy_status_file")
    if not filename:
        return {}
    try:
        report = json.loads(Path(filename).read_text())
        sampled = dt.datetime.fromisoformat(report["checked_at"]).timestamp()
        if not 0 <= now - sampled <= float(config.get("proxy_status_max_age_seconds", 420)):
            return {"proxy:monitor": "Authenticated proxy checks are overdue"}
        if report.get("error"):
            return {"proxy:monitor": "Probe failed; inspect service and monitoring account"}
        failed = [
            name
            for name, item in report["profiles"].items()
            if not item["healthy"] and int(item.get("failures", 0)) >= 2
        ]
        # One incident for the failing set prevents a complete outage sending 16 messages.
        return (
            {"proxy:delivery": "Authenticated HTTPS failed: " + ", ".join(sorted(failed))}
            if failed
            else {}
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"proxy:monitor": "Authenticated proxy check report is missing or invalid"}


def gemini_alerts(config: dict[str, Any], now: float) -> dict[str, str]:
    filename = config.get("gemini_status_file")
    if not filename:
        return {}
    try:
        report = json.loads(Path(filename).read_text())
        sampled = dt.datetime.fromisoformat(report["checked_at"]).timestamp()
        if not 0 <= now - sampled <= float(config.get("gemini_status_max_age_seconds", 10800)):
            return {"gemini:monitor": "Gemini browser canary has not checked in"}
        kind = report["kind"]
        if kind == "delivery":
            # Each failed scheduled check adds two samples after its immediate retry.
            if int(report["streak"]) < 4:
                return {"gemini:monitor": "Waiting for a second scheduled Gemini check"}
            return {
                "gemini:delivery": "Gemini did not answer the browser canary: " + report["outcome"]
            }
        if kind == "monitor":
            return {"gemini:monitor": "Gemini browser canary could not verify submission"}
        if kind == "healthy":
            return {}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"gemini:monitor": "Gemini browser canary report is missing or invalid"}


def backup_alerts(config: dict[str, Any], now: float) -> dict[str, str]:
    folder = Path(config["backup_dir"])
    try:
        snapshots = [
            path
            for path in folder.iterdir()
            if path.is_dir()
            and not path.is_symlink()
            and (path / "keyholder.sqlite3").is_file()
            and (path / "keyholder.env").is_file()
        ]
        newest = max(
            ((path / "keyholder.sqlite3").stat().st_mtime for path in snapshots), default=0
        )
    except OSError:
        newest = 0
    age_hours = (now - newest) / 3600 if newest else float("inf")
    if age_hours > float(config["backup_max_age_hours"]):
        age = "missing" if newest == 0 else f"{human_duration(now - newest)} old"
        return {"backup:age": f"Latest recovery snapshot is {age}"}
    return {}


def offsite_backup_alerts(config: dict[str, Any], now: float) -> dict[str, str]:
    path = config.get("offsite_backup_status_file", "")
    if not path:
        return {}
    try:
        status = json.loads(Path(path).read_text())
        captured = dt.datetime.fromisoformat(status["capture_started_at"])
        uploaded = dt.datetime.fromisoformat(status["uploaded_at"])
        if captured.tzinfo is None or uploaded.tzinfo is None:
            raise ValueError("UTC timestamps required")
        if not captured.timestamp() <= uploaded.timestamp() <= now + 300:
            raise ValueError("Invalid completion order")
        maximum_age = float(config.get("offsite_backup_max_age_hours", 24)) * 3600
        if now - captured.timestamp() <= maximum_age:
            return {}
        return {
            "backup:offsite": (
                "Encrypted off-server backup is overdue: "
                f"captured at {utc_label(captured.timestamp())}; "
                f"age {human_duration(now - captured.timestamp())}; "
                f"maximum allowed {human_duration(maximum_age)}"
            )
        }
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"backup:offsite": "Encrypted off-server recovery backup is missing, invalid or overdue"}


def storage_alerts(config: dict[str, Any], now: float) -> dict[str, str]:
    filename = config.get("storage_status_file", "")
    if not filename:
        return {}
    try:
        value = json.loads(Path(filename).read_text())
        checked = dt.datetime.fromisoformat(value["checked_at"])
        if (
            checked.tzinfo is None
            or not 0
            <= now - checked.timestamp()
            <= float(config.get("storage_status_max_age_hours", 26)) * 3600
        ):
            raise ValueError("Stale storage report")
        alerts = {}
        if value.get("blocked") or value.get("operation_blocked"):
            alerts["storage:blocked"] = (
                "B2 upload blocked; inspect budgets, protected data and unfinished reservations"
            )
        for scope, state in value["scopes"].items():
            percent = state.get("percent")
            details = ""
            if all(
                isinstance(state.get(field), (int, float))
                for field in ("used_bytes", "budget_bytes")
            ):
                details = (
                    f" Used: {human_bytes(state['used_bytes'])}; "
                    f"budget: {human_bytes(state['budget_bytes'])}; "
                    f"reserved: {human_bytes(state.get('reserved_bytes', 0))}."
                )
            if state.get("stale") or percent is None:
                alerts["storage:" + scope + ":critical"] = (
                    "B2 " + scope + " usage measurement is missing or stale"
                )
            elif percent >= 90:
                alerts["storage:" + scope + ":critical"] = (
                    "B2 " + scope + f" storage critical ({percent:.1f}% full); "
                    "safe cleanup or capacity review required." + details
                )
            elif percent >= 80:
                alerts["storage:" + scope] = (
                    "B2 "
                    + scope
                    + f" storage {percent:.1f}% full; review growth and retention."
                    + details
                )
        return alerts
    except (OSError, ValueError, KeyError, TypeError):
        return {"storage:status": "B2 capacity report is missing, invalid or stale"}


def baseline_by_user(db: sqlite3.Connection, current_hour: str) -> dict[int, float]:
    rows = db.execute(
        """
        SELECT user_id, AVG(hourly_traffic) FROM (
          SELECT user_id, created_at, SUM(used_traffic) AS hourly_traffic
          FROM node_user_usages
          WHERE created_at >= datetime(?, '-7 days') AND created_at < ?
          GROUP BY user_id, created_at
          HAVING SUM(used_traffic) > 0
        )
        GROUP BY user_id
        """,
        (current_hour, current_hour),
    )
    return {int(user_id): float(value) for user_id, value in rows}


def remote_hosts(items: list[dict[str, str]]) -> tuple[dict[str, str], dict[str, Any]]:
    alerts, snapshots = {}, {}
    for item in items:
        name = item["name"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
            raise ValueError("Invalid remote host label")
        prefix = f"remote:{name}"
        try:
            response = subprocess.run(
                [
                    "ssh",
                    "-F",
                    item["ssh_config"],
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=3",
                    item["target"],
                    "status",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            if len(response.stdout) > 65536:
                raise ValueError("Oversize telemetry")
            snapshot = json.loads(response.stdout)
            if (
                not isinstance(snapshot, dict)
                or not isinstance(snapshot.get("metrics"), dict)
                or not isinstance(snapshot.get("services"), dict)
                or not isinstance(snapshot.get("guard"), dict)
                or not isinstance(snapshot["guard"].get("entry_permitted"), bool)
            ):
                raise ValueError("Invalid telemetry structure")
            metrics = snapshot["metrics"]
            failed = [key for key, value in snapshot["services"].items() if value != "active"]
            if failed or not snapshot["guard"]["entry_permitted"]:
                alerts[prefix + ":service"] = (
                    f"{name}: entry/control services unhealthy; "
                    + (
                        "inactive services: " + ", ".join(sorted(failed))
                        if failed
                        else "services active"
                    )
                    + (
                        "; customer entry closed by heartbeat guard"
                        if not snapshot["guard"]["entry_permitted"]
                        else ""
                    )
                )
            if "backhauls" in snapshot:
                paths = snapshot["backhauls"]
                if not isinstance(paths, dict):
                    raise ValueError("Invalid backhaul telemetry")
                healthy = sum(str(value).partition(" ")[0] == "UP" for value in paths.values())
                if not healthy:
                    alerts[prefix + ":backhaul"] = f"{name}: no healthy foreign backhaul"
                elif healthy < 2:
                    alerts[prefix + ":redundancy"] = f"{name}: foreign backhaul redundancy lost"
            disk = 100 * metrics["disk_used_gib"] / metrics["disk_total_gib"]
            if disk >= 80:
                alerts[prefix + ":disk"] = (
                    f"{name}: root disk is {disk:.1f}% full; "
                    f"{metrics['disk_used_gib']:.2f} GiB used "
                    f"of {metrics['disk_total_gib']:.2f} GiB"
                )
            if metrics["memory_available_mib"] < 200:
                alerts[prefix + ":memory"] = (
                    f"{name}: available RAM is {metrics['memory_available_mib']:.1f} MiB "
                    "(warning below 200 MiB)"
                )
            if metrics["load_1_5_15"][1] > metrics["cpus"] * 1.5:
                alerts[prefix + ":cpu"] = (
                    f"{name}: five-minute load is {metrics['load_1_5_15'][1]:.2f} "
                    f"across {metrics['cpus']} CPU cores"
                )
            snapshots[name] = snapshot
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            ZeroDivisionError,
        ):
            alerts[prefix + ":unavailable"] = f"{name}: telemetry unavailable"
    return alerts, snapshots


def user_alerts(
    config: dict[str, Any], previous: dict[str, Any], now: dt.datetime
) -> tuple[dict[str, str], dict[str, int]]:
    current_hour = now.replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
    sql = "SELECT id,username,status,used_traffic,data_limit,expire FROM users ORDER BY id"
    if config.get("marzban_mysql_config"):
        from scripts.mysql_database import literal, load_config, query

        settings = load_config(Path(config["marzban_mysql_config"]))
        rows = query(settings, sql)
        history = query(
            settings,
            "SELECT user_id,AVG(hourly_traffic) AS baseline FROM ("
            "SELECT user_id,created_at,SUM(used_traffic) AS hourly_traffic "
            "FROM node_user_usages WHERE created_at >= DATE_SUB("
            + literal(current_hour)
            + ", INTERVAL 7 DAY) AND created_at < "
            + literal(current_hour)
            + " GROUP BY user_id,created_at HAVING SUM(used_traffic)>0) AS hours GROUP BY user_id",
        )
        baseline = {int(row["user_id"]): float(row["baseline"] or 0) for row in history}
    else:
        path = Path(config["marzban_db"])
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            baseline = baseline_by_user(db, current_hour)
            rows = db.execute(sql).fetchall()
    alerts: dict[str, str] = {}
    if len(rows) < int(config["required_user_count"]):
        alerts["marzban:users"] = (
            f"Marzban has {len(rows)} users; expected at least {config['required_user_count']}"
        )
    counters: dict[str, int] = {}
    old_counters = previous.get("user_counters", {})
    old_time = float(previous.get("sampled_at", now.timestamp()))
    elapsed = max(now.timestamp() - old_time, 1)
    for row in rows:
        user_id = str(row["id"])
        username = str(row["username"])
        used = int(row["used_traffic"] or 0)
        counters[user_id] = used
        limit = int(row["data_limit"] or 0)
        expire = int(row["expire"] or 0)
        reasons = []
        if limit and used >= limit:
            reasons.append("quota exhausted")
        if expire and expire <= now.timestamp():
            reasons.append("expired")
        if str(row["status"]) in {"limited", "expired"} and not reasons:
            reasons.append(str(row["status"]))
        if reasons:
            alerts[f"user:{user_id}:account"] = (
                f"User {username}: {', '.join(reasons)}. {quota_details(used, limit)}"
                + (
                    f"; expired at {utc_label(expire)}"
                    if expire and expire <= now.timestamp()
                    else ""
                )
            )
            continue
        if str(row["status"]) not in {"active", "on_hold"}:
            alerts[f"user:{user_id}:status"] = f"User {username} status is {row['status']}"
        limit = int(row["data_limit"] or 0)
        if limit > 0:
            percent = 100 * used / limit
            crossed = [int(x) for x in config["quota_warning_percent"] if percent >= float(x)]
            if crossed:
                threshold = max(crossed)
                alerts[f"user:{user_id}:quota"] = (
                    f"User {username} has used {percent:.1f}% of quota (threshold {threshold}%). "
                    f"{quota_details(used, limit)}"
                )
        expire = int(row["expire"] or 0)
        if expire > 0:
            days = (expire - now.timestamp()) / 86400
            crossed_days = [int(x) for x in config["expiry_warning_days"] if days <= float(x)]
            if crossed_days:
                threshold = min(crossed_days)
                alerts[f"user:{user_id}:expiry"] = (
                    f"User {username} expires in {human_duration(expire - now.timestamp())} "
                    f"at {utc_label(expire)} "
                    f"(threshold {threshold} days)"
                )
        old = int(old_counters.get(user_id, used))
        delta = max(used - old, 0)
        rate = delta * 3600 / elapsed
        historical = baseline.get(int(row["id"]), 0)
        if (
            delta >= float(config["traffic_min_gib"]) * GIB
            and rate >= float(config["traffic_rate_gib_per_hour"]) * GIB
            and (
                historical == 0 or rate >= historical * float(config["traffic_baseline_multiplier"])
            )
        ):
            alerts[f"user:{user_id}:traffic"] = (
                f"User {username} traffic rate is approximately {human_bytes(rate)}/hour; "
                f"{human_bytes(delta)} used in {human_duration(elapsed)}; "
                f"hourly baseline: {human_bytes(historical) if historical else 'not available'}"
            )
    return alerts, counters


def load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    handle, temporary = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(handle, "w") as file:
            json.dump(state, file, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def request_timeout(env: dict[str, str], key: str) -> float:
    value = float(env.get(key, "10"))
    if not math.isfinite(value) or not 1 <= value <= 60:
        raise ValueError("Monitor request timeout must be 1–60 seconds")
    return value


def telegram(env: dict[str, str], text: str) -> bool:
    token = env.get("KEYHOLDER_ALERT_BOT_TOKEN")
    chat = env.get("KEYHOLDER_ALERT_CHAT_ID")
    if not token or not chat:
        return False
    base = env.get("KEYHOLDER_ALERT_API_BASE", "https://api.telegram.org").rstrip("/")
    endpoint = urllib.parse.urlsplit(base)
    local = endpoint.hostname in {"127.0.0.1", "::1", "localhost"}
    if (
        endpoint.scheme not in {"http", "https"}
        or not endpoint.hostname
        or (endpoint.scheme != "https" and not local)
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("Alert API endpoint requires HTTPS or loopback HTTP")
    timeout = request_timeout(env, "KEYHOLDER_ALERT_REQUEST_TIMEOUT")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for offset in range(0, len(text), 3500):
        body = urllib.parse.urlencode(
            {
                "chat_id": chat,
                "text": text[offset : offset + 3500],
                "disable_web_page_preview": "true",
            }
        ).encode()
        request = urllib.request.Request(f"{base}/bot{token}/sendMessage", data=body, method="POST")
        with opener.open(request, timeout=timeout) as response:
            if not json.load(response).get("ok"):
                raise ValueError("Telegram rejected alert delivery")

    return True


def heartbeat(env: dict[str, str]) -> None:
    url = env.get("KEYHOLDER_HEARTBEAT_URL")
    if not url:
        return
    request = urllib.request.Request(url, headers={"User-Agent": "keyholder-monitor/1"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        request, timeout=request_timeout(env, "KEYHOLDER_HEARTBEAT_REQUEST_TIMEOUT")
    ):
        pass


def summarize(prefix: str, alerts: dict[str, str]) -> str:
    recovered = prefix == "RECOVERED"
    lines = [f"{prefix} on {socket.gethostname()}"]
    for key, message in sorted(alerts.items()):
        lines.append("")
        lines.append(
            f"{severity_for_key(key).title()}: {message}"
            if not recovered
            else f"Cleared: {message}"
        )
        lines.append(f"Incident key: {key}")
        if not recovered:
            lines.append(
                "Next step: " + RULES.get(rule_for_key(key), "Inspect the affected component.")
            )
    return "\n".join(lines)


def infrastructure_healthy(alerts: dict[str, str]) -> bool:
    return not any(not key.startswith("user:") for key in alerts)


def notification_signature(key: str, message: str) -> str:
    """Suppress changing measurements while retaining meaningful severity changes."""
    if key.endswith(":quota"):
        match = re.search(r"threshold ([0-9]+)%", message)
        return f"{key}:{match.group(1)}" if match else key
    if key.endswith(":expiry"):
        match = re.search(r"threshold ([0-9]+) days", message)
        return f"{key}:{match.group(1)}" if match else key
    if key.endswith(":status") or key.startswith(("container:", "systemd:")):
        return f"{key}:{message}"
    return key


def terminal_notifications(
    alerts: dict[str, str], previous: dict[str, Any], now: float, config: dict[str, Any]
) -> tuple[dict[str, Any], set[str], set[str]]:
    tracking = {}
    reminders: set[str] = set()
    silenced: set[str] = set()
    for key in alerts:
        if not key.endswith(":account"):
            continue
        old = previous.get("terminal_accounts", {}).get(key, {})
        entry = {"since": float(old.get("since", now)), "last_sent": float(old.get("last_sent", 0))}
        tracking[key] = entry
        if now - entry["since"] >= float(config["terminal_silence_hours"]) * 3600:
            silenced.add(key)
        elif (
            entry["last_sent"]
            and now - entry["last_sent"] >= float(config["terminal_reminder_hours"]) * 3600
        ):
            reminders.add(key)
    return tracking, reminders, silenced


RULES = {
    "user.quota": "Check /usage USER and confirm a top-up before changing quota.",
    "user.expiry": "Confirm renewal and extend the expiry in Marzban.",
    "user.account": "Check /usage USER, then renew the exhausted quota or expired time in Marzban.",
    "user.status": "Check the account in Marzban for an intentional disable.",
    "user.traffic": "Check /usage USER for the busiest node and ask about sustained high usage.",
    "host.disk": "Run df -h / and locate growing logs or backups before freeing space.",
    "host.inode": "Run df -i / and find directories with many small files.",
    "host.memory": "Run free -m and top -o %MEM to find the biggest consumers.",
    "host.swap": "Run vmstat 1 5 and check si/so for ongoing paging.",
    "host.cpu": "Run top and vmstat 1 5 to check busy processes, I/O wait and steal.",
    "host.conntrack": "Compare nf_conntrack_count with nf_conntrack_max and check kernel drops.",
    "service.container": "Container stopped/unhealthy; inspect its health and logs.",
    "service.systemd": "Required unit inactive; inspect its status and journal.",
    "service.http": "HTTP probe failed; inspect origin, TLS, gateway and upstream.",
    "service.tcp": "TCP listener unavailable; inspect the owning service.",
    "service.proxy": "Test a named profile from an affected ISP, then check its backhaul logs.",
    "service.remote": "Check the entry guard and node, then inspect the reported backhaul or unit.",
    "gemini.delivery": "Try a domestic profile prompt and check the active exit's canary log.",
    "service.tls": "Certificate needs attention; run tls status and inspect renewal service.",
    "backup.age": "Recovery snapshot overdue; run system backup and verify integrity.",
    "backup.offsite": "Offsite backup overdue; inspect recovery service, storage and credentials.",
    "storage.blocked": "Uploads blocked; review storage budgets and unfinished reservations.",
    "storage.status": "Storage report unavailable; inspect the capacity reporting job.",
    "storage.receipts": "Receipt storage pressure; review retention and protected receipts.",
    "storage.recovery": "Recovery storage pressure; inspect retention and backup capacity.",
    "marzban.usage": "Usage DB unavailable; inspect permissions and database health.",
    "marzban.users": "Inventory below expected minimum; inspect the panel inventory.",
}


def rule_for_key(key: str) -> str:
    if key.startswith("tls:"):
        return "service.tls"
    if key.startswith("remote:"):
        resource = key.rsplit(":", 1)[-1]
        if resource in {"cpu", "disk", "memory"}:
            return "host." + resource
        return "service.remote"
    if key.startswith("proxy:"):
        return "service.proxy"
    parts = key.split(":")
    if parts[0] == "user" and len(parts) == 3:
        return "user." + parts[2]
    if parts[0] in {"disk", "inode", "memory", "swap", "cpu", "conntrack"}:
        return "host." + parts[0]
    if parts[0] in {"container", "systemd", "http", "tcp"}:
        return "service." + parts[0]
    return ".".join(parts[:2])


def telegram_delay(key: str) -> int | None:
    rule = rule_for_key(key)
    if key in {"gemini:delivery", "proxy:delivery"}:
        return 0
    if key.startswith("remote:") and key.endswith((":service", ":backhaul")):
        return 120
    if rule == "user.traffic":
        return 120
    if rule.startswith("user.") or key in {"disk:critical", "inode:critical", "conntrack:critical"}:
        return 0
    if rule.startswith("host."):
        return 240
    return None


def severity_for_key(key: str) -> str:
    if key.startswith("remote:") and key.endswith((":unavailable", ":service", ":backhaul")):
        return "critical"
    if (
        key == "backup:offsite"
        or key in {"storage:blocked", "storage:status"}
        or key.endswith(":critical")
        or key.startswith(("container:", "systemd:", "http:", "tcp:", "marzban:", "proxy:"))
    ):
        return "critical"
    return "warning"


def load_controls(state_path: Path) -> dict[str, Any]:
    path = state_path.with_name("controls.json")
    if not path.exists():
        return {"acks": {}, "silences": {}, "disabled_rules": []}
    private_file(path)
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or set(value) != {"acks", "silences", "disabled_rules"}:
        raise ValueError("Invalid alert controls")
    return value


def control_alerts(
    config: dict[str, Any], action: str, target: str, hours: float, confirmed: bool
) -> dict[str, Any]:
    path = Path(config["state_file"])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        controls = load_controls(path)
        state = load_state(path)
        if action == "list":
            return {"rules": RULES, "controls": controls, "incidents": state.get("incidents", {})}
        if action in {"rule-disable", "rule-enable"}:
            if target not in RULES:
                raise ValueError("Unknown rule; use monitor controls")
            if action == "rule-disable" and not confirmed:
                raise ValueError("Disabling a notification rule requires confirmation")
            disabled = set(controls["disabled_rules"])
            if action == "rule-disable":
                disabled.add(target)
            else:
                disabled.discard(target)
            controls["disabled_rules"] = sorted(disabled)
        elif action in {"ack", "unack", "silence", "unsilence"}:
            incident = state.get("incidents", {}).get(target)
            if not incident and action in {"ack", "silence"}:
                raise ValueError("Alert is not active; use monitor status for its exact key")
            if action == "ack":
                controls["acks"][target] = incident["id"]
            elif action == "unack":
                controls["acks"].pop(target, None)
            elif action == "silence":
                if not 0 < hours <= 168:
                    raise ValueError(
                        "Silence duration must be greater than zero and at most 168 hours"
                    )
                controls["silences"][target] = time.time() + hours * 3600
            else:
                controls["silences"].pop(target, None)
        else:
            raise ValueError("Unknown alert control action")
        save_state(path.with_name("controls.json"), controls)
        return {"action": action, "target": target, "controls": controls}


def incident_views(
    alerts: dict[str, str], previous: dict[str, Any], controls: dict[str, Any], now: float
) -> tuple[dict[str, Any], set[str]]:
    incidents: dict[str, Any] = {}
    suppressed: set[str] = set()
    for key, message in alerts.items():
        signature = notification_signature(key, message)
        old = previous.get("incidents", {}).get(key, {})
        same = old.get("signature") == signature
        identity = old["id"] if same else uuid.uuid4().hex[:12]
        rule = rule_for_key(key)
        status = "active"
        if rule in controls["disabled_rules"]:
            status = "rule_disabled"
        elif float(controls["silences"].get(key, 0)) > now:
            status = "silenced"
        elif controls["acks"].get(key) == identity:
            status = "acknowledged"
        if status != "active":
            suppressed.add(key)
        incidents[key] = {
            "id": identity,
            "key": key,
            "rule": rule,
            "severity": severity_for_key(key),
            "message": message,
            "signature": signature,
            "notification_state": status,
            "first_seen": old["first_seen"] if same else now,
            "last_seen": now,
            "guidance": RULES.get(rule, "Inspect the affected component."),
        }
    return incidents, suppressed


def run(config: dict[str, Any], notify: bool = True) -> dict[str, Any]:
    state_path = Path(config["state_file"])
    state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with state_path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        return run_locked(config, notify)


def run_locked(config: dict[str, Any], notify: bool = True) -> dict[str, Any]:
    now = utc_now()
    state_path = Path(config["state_file"])
    previous = load_state(state_path)
    alerts: dict[str, str] = {}
    alerts.update(container_alerts(config["containers"]))
    alerts.update(systemd_alerts(config["systemd_units"]))
    alerts.update(failed_job_alerts(config.get("systemd_failed_units", [])))
    alerts.update(resource_alerts(config))
    alerts.update(network_alerts(config))
    alerts.update(certificate_alerts(config.get("certificate_checks", [])))
    alerts.update(proxy_alerts(config, now.timestamp()))
    alerts.update(gemini_alerts(config, now.timestamp()))
    alerts.update(backup_alerts(config, now.timestamp()))
    alerts.update(offsite_backup_alerts(config, now.timestamp()))
    alerts.update(storage_alerts(config, now.timestamp()))
    remote_alerts, remote_snapshots = remote_hosts(config.get("remote_hosts", []))
    alerts.update(remote_alerts)
    try:
        per_user, counters = user_alerts(config, previous, now)
        alerts.update(per_user)
    except (OSError, sqlite3.Error, ValueError):
        alerts["marzban:usage"] = "Marzban usage database could not be inspected"
        counters = previous.get("user_counters", {})

    terminal, reminders, silenced = terminal_notifications(
        alerts, previous, now.timestamp(), config
    )
    controls = load_controls(state_path)
    incidents, suppressed = incident_views(alerts, previous, controls, now.timestamp())
    silenced |= suppressed
    clean_controls = {
        "acks": {
            key: identity
            for key, identity in controls["acks"].items()
            if key in incidents and incidents[key]["id"] == identity
        },
        "silences": {
            key: until
            for key, until in controls["silences"].items()
            if float(until) > now.timestamp()
        },
        "disabled_rules": controls["disabled_rules"],
    }
    if clean_controls != controls:
        save_state(state_path.with_name("controls.json"), clean_controls)
    for key in silenced:
        if key in incidents and incidents[key]["notification_state"] == "active":
            incidents[key]["notification_state"] = "automatic_silence"
    for key, incident in incidents.items():
        if incident["notification_state"] == "active":
            delay = telegram_delay(key)
            if delay is None:
                incident["notification_state"] = "status_only"
                silenced.add(key)
            elif now.timestamp() - incident["first_seen"] < delay:
                incident["notification_state"] = "pending_confirmation"
                silenced.add(key)
    notified_alerts = {
        key: value
        for key, value in previous.get("notified_alerts", {}).items()
        if telegram_delay(key) is not None
    }
    notification_ids = dict(previous.get("notified_incidents", {}))
    for key in notified_alerts.keys() & incidents.keys():
        notification_ids.setdefault(key, incidents[key]["id"])
    new = {
        key: value
        for key, value in alerts.items()
        if key not in silenced
        and (
            key in reminders
            or key not in notified_alerts
            or notification_ids.get(key) != incidents[key]["id"]
            or notification_signature(key, value)
            != notification_signature(key, str(notified_alerts[key]))
        )
    }
    recovered_all = {
        key: value
        for key, value in notified_alerts.items()
        if key not in alerts
        and not (
            key in {"gemini:delivery", "proxy:delivery"}
            and key.replace(":delivery", ":monitor") in alerts
        )
        and not (key.startswith("remote:") and key.rsplit(":", 1)[0] + ":unavailable" in alerts)
    }
    muted_recoveries = {
        key
        for key in recovered_all
        if rule_for_key(key) in controls["disabled_rules"]
        or float(controls["silences"].get(key, 0)) > now.timestamp()
    }
    recovered = {key: value for key, value in recovered_all.items() if key not in muted_recoveries}
    env_path = Path(config["secrets_file"])
    env = parse_env(env_path)
    if env_path.exists():
        private_file(env_path)
    delivery_error = None
    delivered_alerts = {
        key: value for key, value in notified_alerts.items() if key not in muted_recoveries
    }
    if notify:
        try:
            sections = []
            if new:
                sections.append(summarize("ALERT", new))
            if recovered:
                sections.append(summarize("RECOVERED", recovered))
            if sections and telegram(env, "\n\n".join(sections)):
                delivered_alerts.update(new)
                for key in new:
                    notification_ids[key] = incidents[key]["id"]
                for key in recovered:
                    delivered_alerts.pop(key, None)
                    notification_ids.pop(key, None)
                for key in new.keys() & terminal.keys():
                    terminal[key]["last_sent"] = now.timestamp()
            # Customer warnings must not make the host heartbeat report an outage.
            if infrastructure_healthy(alerts):
                heartbeat(env)
        except Exception as error:
            delivery_error = type(error).__name__

    metrics = system_metrics()
    old_metrics = previous.get("metrics", {})
    total_delta = metrics["cpu_total_ticks"] - old_metrics.get(
        "cpu_total_ticks", metrics["cpu_total_ticks"]
    )
    idle_delta = metrics["cpu_idle_ticks"] - old_metrics.get(
        "cpu_idle_ticks", metrics["cpu_idle_ticks"]
    )
    metrics["cpu_busy_percent"] = (
        round(max(0, min(100, 100 * (1 - idle_delta / total_delta))), 1)
        if total_delta > 0
        else None
    )
    result = {
        "alert_contract_version": 1,
        "metrics": metrics,
        "remote_hosts": remote_snapshots,
        "incidents": incidents,
        "terminal_accounts": terminal,
        "silenced_alerts": sorted(silenced),
        "healthy": not alerts,
        "checked_at": now.isoformat(),
        "alert_count": len(alerts),
        "alerts": alerts,
        "notified_alerts": delivered_alerts,
        "notified_incidents": {
            key: value for key, value in notification_ids.items() if key in delivered_alerts
        },
        "new_alerts": sorted(new),
        "recovered_alerts": sorted(recovered),
        "notification_error": delivery_error,
        "sampled_at": now.timestamp(),
        "user_counters": counters,
    }
    save_state(state_path, result)
    return result


def public_result(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "alert_contract_version": 1,
        "healthy": bool(state.get("healthy")),
        "checked_at": state.get("checked_at"),
        "alert_count": int(state.get("alert_count", 0)),
        "alerts": state.get("alerts", {}),
        "notification_error": state.get("notification_error"),
        "metrics": state.get("metrics", {}),
        "remote_hosts": state.get("remote_hosts", {}),
        "incidents": state.get("incidents", {}),
        "silenced_alerts": state.get("silenced_alerts", []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("/etc/keyholder/monitor.json"))
    parser.add_argument(
        "--metrics", action="store_true", help="Read live system metrics without a check"
    )
    parser.add_argument(
        "--control",
        choices=["list", "ack", "unack", "silence", "unsilence", "rule-disable", "rule-enable"],
    )
    parser.add_argument("--target", default="")
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--confirmed", action="store_true")
    parser.add_argument("--status", action="store_true", help="Read the last result only")
    parser.add_argument("--no-notify", action="store_true", help="Run checks without notifications")
    parser.add_argument("--test-alert", action="store_true", help="Send one Telegram test alert")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.control:
            print(
                json.dumps(
                    control_alerts(config, args.control, args.target, args.hours, args.confirmed)
                )
            )
            return 0
        if args.metrics:
            metrics = system_metrics()
            previous = load_state(Path(config["state_file"]))
            metrics["cpu_busy_percent"] = previous.get("metrics", {}).get("cpu_busy_percent")
            metrics["cpu_sampled_at"] = previous.get("checked_at")
            metrics["remote_hosts"] = previous.get("remote_hosts", {})
            print(json.dumps(metrics))
            return 0
        if args.test_alert:
            env_path = Path(config["secrets_file"])
            private_file(env_path)
            if not telegram(
                parse_env(env_path), f"TEST ALERT from {socket.gethostname()} monitoring"
            ):
                raise ValueError("Telegram alerting is not configured")
            print(json.dumps({"healthy": True, "telegram": "delivered"}))
            return 0
        state = (
            load_state(Path(config["state_file"]))
            if args.status
            else run(config, notify=not args.no_notify)
        )
        print(json.dumps(public_result(state), ensure_ascii=False))
        return 0 if state.get("healthy") else 1
    except ValueError as error:
        message = str(error) if args.control else "monitor execution failed"
        print(json.dumps({"healthy": False, "error": message}))
        return 2
    except Exception:
        print(json.dumps({"healthy": False, "error": "monitor execution failed"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
