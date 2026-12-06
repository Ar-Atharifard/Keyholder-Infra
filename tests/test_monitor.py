import datetime as dt
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from scripts import monitor
from scripts.admin import host


def database(path: Path) -> None:
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE users (
          id INTEGER PRIMARY KEY, username TEXT, status TEXT, used_traffic INTEGER,
          data_limit INTEGER, expire INTEGER
        );
        CREATE TABLE node_user_usages (
          id INTEGER PRIMARY KEY, created_at DATETIME, user_id INTEGER,
          node_id INTEGER, used_traffic INTEGER
        );
        """
    )
    db.commit()
    db.close()


def config(path: Path) -> dict[str, object]:
    return {
        "marzban_db": str(path),
        "required_user_count": 1,
        "quota_warning_percent": [80, 95],
        "expiry_warning_days": [7, 3, 1],
        "traffic_min_gib": 1,
        "traffic_rate_gib_per_hour": 20,
        "traffic_baseline_multiplier": 3,
    }


def test_user_quota_expiry_and_status_come_from_marzban(tmp_path: Path) -> None:
    path = tmp_path / "marzban.sqlite3"
    database(path)
    now = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    db = sqlite3.connect(path)
    db.execute(
        "INSERT INTO users VALUES (1, 'alice', 'disabled', ?, ?, ?)",
        (96 * monitor.GIB, 100 * monitor.GIB, int(now.timestamp() + 2 * 86400)),
    )
    db.commit()
    db.close()
    alerts, counters = monitor.user_alerts(config(path), {}, now)
    assert "Used: 96.00 GiB; allowance: 100.00 GiB; remaining: 4.00 GiB" in alerts["user:1:quota"]
    assert "2 days" in alerts["user:1:expiry"]
    assert "2026-01-03 00:00 UTC" in alerts["user:1:expiry"]
    assert counters == {"1": 96 * monitor.GIB}
    assert set(alerts) == {"user:1:status", "user:1:quota", "user:1:expiry"}
    assert "alice" in " ".join(alerts.values())


def test_traffic_anomaly_requires_absolute_and_relative_thresholds(tmp_path: Path) -> None:
    path = tmp_path / "marzban.sqlite3"
    database(path)
    now = dt.datetime(2026, 1, 8, 12, tzinfo=dt.UTC)
    db = sqlite3.connect(path)
    db.execute("INSERT INTO users VALUES (1, 'alice', 'active', ?, NULL, NULL)", (6 * monitor.GIB,))
    db.execute(
        "INSERT INTO node_user_usages VALUES (1, '2026-01-08 10:00:00', 1, NULL, ?)",
        (2 * monitor.GIB,),
    )
    db.commit()
    db.close()
    previous = {"sampled_at": now.timestamp() - 900, "user_counters": {"1": 0}}
    alerts, _ = monitor.user_alerts(config(path), previous, now)
    assert "user:1:traffic" in alerts


def test_baseline_sums_all_nodes_before_averaging_hours(tmp_path: Path) -> None:
    path = tmp_path / "usage.sqlite3"
    database(path)
    with sqlite3.connect(path) as db:
        db.executemany(
            "INSERT INTO node_user_usages VALUES (?, ?, 1, ?, ?)",
            [
                (1, "2026-01-08 09:00:00", None, 100),
                (2, "2026-01-08 09:00:00", 1, 200),
                (3, "2026-01-08 10:00:00", 1, 500),
                (4, "2026-01-08 12:00:00", 1, 9999),
                (5, "2025-12-01 09:00:00", 1, 9999),
            ],
        )
        assert monitor.baseline_by_user(db, "2026-01-08 12:00:00") == {1: 400}


def test_state_is_private_and_public_result_omits_counters(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    monitor.save_state(path, {"healthy": True, "user_counters": {"1": 5}})
    assert path.stat().st_mode & 0o777 == 0o600
    assert "user_counters" not in monitor.public_result(json.loads(path.read_text()))


def test_missing_telegram_credentials_do_not_mark_alert_delivered(tmp_path: Path) -> None:
    config_path = tmp_path / "monitor.json"
    state_path = tmp_path / "state.json"
    db_path = tmp_path / "marzban.sqlite3"
    backup = tmp_path / "backup"
    backup.mkdir()
    database(db_path)
    db = sqlite3.connect(db_path)
    db.execute("INSERT INTO users VALUES (1, 'alice', 'limited', 0, NULL, NULL)")
    db.commit()
    db.close()
    supplied = {
        "state_file": str(state_path),
        "secrets_file": str(tmp_path / "missing.env"),
        "marzban_db": str(db_path),
        "backup_dir": str(backup),
        "backup_max_age_hours": 999999,
    }
    config_path.write_text(json.dumps(supplied))
    result = monitor.run(monitor.load_config(config_path), notify=True)
    assert result["alerts"]
    assert result["notified_alerts"] == {}


def test_telegram_without_credentials_is_not_delivered() -> None:
    assert monitor.telegram({}, "test") is False


def test_customer_warning_does_not_suppress_infrastructure_heartbeat() -> None:
    assert monitor.infrastructure_healthy({"user:1:quota": "quota warning"}) is True
    assert monitor.infrastructure_healthy({"http:public": "unreachable"}) is False


def test_notification_signatures_suppress_measurement_noise_but_keep_escalations() -> None:
    first = "User alice has used 80.1% of quota (threshold 80%)"
    changed = "User alice has used 84.9% of quota (threshold 80%)"
    escalated = "User alice has used 95.1% of quota (threshold 95%)"
    assert monitor.notification_signature("user:1:quota", first) == monitor.notification_signature(
        "user:1:quota", changed
    )
    assert monitor.notification_signature(
        "user:1:quota", changed
    ) != monitor.notification_signature("user:1:quota", escalated)
    assert monitor.notification_signature(
        "user:1:traffic", "Traffic is 20 GiB/hour"
    ) == monitor.notification_signature("user:1:traffic", "Traffic is 30 GiB/hour")


def test_systemd_alerts_only_inactive_units(monkeypatch: pytest.MonkeyPatch) -> None:
    class Result:
        def __init__(self, state: str, returncode: int) -> None:
            self.stdout = state.encode()
            self.returncode = returncode

    def run(command: list[str], **kwargs: object) -> Result:
        return Result("active", 0) if command[-1] == "good.service" else Result("failed", 3)

    monkeypatch.setattr(subprocess, "run", run)
    assert monitor.systemd_alerts(["good.service", "bad.service"]) == {
        "systemd:bad.service": "Systemd unit bad.service is failed"
    }


def test_alert_configuration_writes_private_file_without_returning_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "monitor.env"
    monitor_config = tmp_path / "monitor.json"
    monitor_config.write_text(json.dumps({"secrets_file": str(destination)}))
    destination.write_text("KEYHOLDER_HEARTBEAT_URL=https://heartbeat.example/original\n")
    monkeypatch.setattr(
        host, "discover_chat_id", lambda token, api_base="https://api.telegram.org": "123456789"
    )
    result = host.configure_alerts(
        {"monitor_config": str(monitor_config)},
        {"bot_token": "123456789:" + "a" * 40, "chat_id": ""},
    )
    assert result == {"configured": True, "chat_id": "123456789"}
    assert destination.stat().st_mode & 0o777 == 0o600
    assert "a" * 40 in destination.read_text()
    assert "a" * 40 not in json.dumps(result)
    assert host.heartbeat_url({"monitor_config": str(monitor_config)}) == (
        "https://heartbeat.example/original"
    )
    host.write_monitor_env(
        {"monitor_config": str(monitor_config)},
        {"KEYHOLDER_HEARTBEAT_URL": "https://heartbeat.example/replacement"},
    )
    saved = host.read_env(destination)
    assert saved["KEYHOLDER_ALERT_BOT_TOKEN"] == "123456789:" + "a" * 40
    assert saved["KEYHOLDER_HEARTBEAT_URL"] == "https://heartbeat.example/replacement"


def test_management_bot_configuration_is_private_and_starts_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "management.env"
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: object) -> object:
        calls.append(command)
        return object()

    monkeypatch.setattr(
        host, "discover_chat_id", lambda token, api_base="https://api.telegram.org": "123456789"
    )
    monkeypatch.setattr(subprocess, "run", run)
    result = host.configure_management_bot(
        {
            "management_bot_env": str(destination),
            "management_bot_service": "keyholder-management-bot.service",
        },
        {"bot_token": "123456789:" + "b" * 40, "chat_id": ""},
    )
    assert result == {"configured": True, "administrator_id": "123456789"}
    assert destination.stat().st_mode & 0o777 == 0o600
    assert calls == [["systemctl", "enable", "--now", "keyholder-management-bot.service"]]


def test_alert_status_is_useful_and_never_returns_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secrets = tmp_path / "monitor.env"
    secrets.write_text(
        "KEYHOLDER_ALERT_BOT_TOKEN=synthetic-secret\n"
        "KEYHOLDER_ALERT_CHAT_ID=123456789\n"
        "KEYHOLDER_HEARTBEAT_URL=\n"
    )
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "checked_at": "2026-01-01T00:00:00+00:00",
                "alerts": {"disk:warning": "warning"},
                "notification_error": None,
            }
        )
    )
    monitor_config = tmp_path / "monitor.json"
    monitor_config.write_text(json.dumps({"secrets_file": str(secrets), "state_file": str(state)}))
    monkeypatch.setattr(
        host,
        "configuration",
        lambda: {"monitor_config": str(monitor_config), "api_container": "test"},
    )

    class Result:
        stdout = b"active\n"

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: Result())
    result = host.execute({"operation": "alerts-status", "args": {}})["result"]
    assert result == {
        "configured": True,
        "timer_active": True,
        "last_check": "2026-01-01T00:00:00+00:00",
        "active_alerts": 1,
        "notification_error": None,
        "heartbeat_configured": False,
    }
    assert "synthetic-secret" not in json.dumps(result)


def test_terminal_accounts_remind_daily_then_silence_and_rearm() -> None:
    config = {"terminal_reminder_hours": 24, "terminal_silence_hours": 72}
    alerts = {"user:1:account": "quota exhausted"}
    start = 1000000.0
    tracking, reminders, silenced = monitor.terminal_notifications(alerts, {}, start, config)
    assert not reminders and not silenced
    tracking["user:1:account"]["last_sent"] = start
    previous = {"terminal_accounts": tracking}
    assert not monitor.terminal_notifications(alerts, previous, start + 3600, config)[1]
    assert monitor.terminal_notifications(alerts, previous, start + 86400, config)[1] == {
        "user:1:account"
    }
    assert monitor.terminal_notifications(alerts, previous, start + 3 * 86400, config)[2] == {
        "user:1:account"
    }
    recovered, _, _ = monitor.terminal_notifications({}, previous, start + 4 * 86400, config)
    assert recovered == {}
    renewed, _, silenced = monitor.terminal_notifications(
        alerts, {"terminal_accounts": recovered}, start + 5 * 86400, config
    )
    assert renewed["user:1:account"]["since"] == start + 5 * 86400
    assert not silenced


def test_exhausted_account_has_one_combined_warning(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite3"
    database(path)
    db = sqlite3.connect(path)
    db.execute("INSERT INTO users VALUES (1, 'alice', 'limited', 100, 100, 1)")
    db.commit()
    db.close()
    alerts, _ = monitor.user_alerts(config(path), {}, dt.datetime.now(dt.UTC))
    assert set(alerts) == {"user:1:account"}
    assert "quota exhausted, expired" in alerts["user:1:account"]
    assert "Used: 100 B; allowance: 100 B; remaining: 0 B" in alerts["user:1:account"]


def test_operator_backup_does_not_mask_stale_database_recovery(tmp_path: Path) -> None:
    operator = tmp_path / "operator-new"
    operator.mkdir()
    (operator / "host.py").write_text("operator-only")
    assert "backup:age" in monitor.backup_alerts(
        {"backup_dir": str(tmp_path), "backup_max_age_hours": 26}, 1000000
    )


@pytest.mark.parametrize(
    "loaded,result,alert",
    [
        ("loaded", "success", False),
        ("loaded", "exit-code", True),
        ("not-found", "success", True),
    ],
)
def test_completed_backup_job_is_not_confused_with_failed_job(
    monkeypatch: pytest.MonkeyPatch, loaded: str, result: str, alert: bool
) -> None:
    def command(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess([], 0, f"LoadState={loaded}\nResult={result}\n".encode())

    monkeypatch.setattr(subprocess, "run", command)
    assert bool(monitor.failed_job_alerts(["backup.service"])) is alert


def test_conntrack_pressure_has_own_rule_and_metrics(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        monitor, "connection_tracking", lambda: {"conntrack_entries": 950, "conntrack_limit": 1000}
    )
    assert monitor.system_metrics()["conntrack_limit"] == 1000
    path = tmp_path / "monitor.json"
    path.write_text("{}")
    path.chmod(0o600)
    cfg = monitor.load_config(path)
    alerts = monitor.resource_alerts(cfg)
    assert "conntrack:critical" in alerts
    assert monitor.rule_for_key("conntrack:critical") == "host.conntrack"
    assert monitor.severity_for_key("conntrack:critical") == "critical"


def test_mysql_user_monitoring_uses_same_alert_policy(tmp_path, monkeypatch):
    from scripts import mysql_database

    calls = []

    def query(settings, sql):
        calls.append(sql)
        if "AVG(hourly_traffic)" in sql:
            return [{"user_id": "1", "baseline": "100"}]
        return [
            {
                "id": "1",
                "username": "alice",
                "status": "limited",
                "used_traffic": "100",
                "data_limit": "100",
                "expire": None,
            }
        ]

    monkeypatch.setattr(mysql_database, "load_config", lambda path: {})
    monkeypatch.setattr(mysql_database, "query", query)
    settings = config(tmp_path / "unused.sqlite3")
    settings["marzban_mysql_config"] = "/etc/keyholder/panel-database.json"
    alerts, counters = monitor.user_alerts(settings, {}, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
    assert counters == {"1": 100}
    assert set(alerts) == {"user:1:account"}
    assert "quota exhausted" in alerts["user:1:account"]
    assert "INTERVAL 7 DAY" in calls[1]
    assert not (tmp_path / "unused.sqlite3").exists()


@pytest.mark.parametrize(
    ("io", "cpu", "expected"),
    [
        (85, 0, "I/O stalls"),
        (0, 60, "CPU contention"),
        (85, 60, "I/O stalls (85% full pressure); CPU contention"),
        (None, None, "cause unclear"),
    ],
)
def test_load_alert_classifies_recent_pressure(monkeypatch, io, cpu, expected):
    def pressure(resource, scope):
        return {("io", "full"): io, ("cpu", "some"): cpu}[resource, scope]

    monkeypatch.setattr(monitor, "pressure_avg10", pressure)
    assert expected in monitor.load_alert(5.7, 2)
