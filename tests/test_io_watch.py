from scripts.io_watch import processes, rates, report


def test_rates_ignore_new_pids_and_counter_resets():
    before = {"1:old": {"read": 100, "write": 200}, "2:same": {"read": 100, "write": 100}}
    after = {
        "1:new": {"pid": 1, "read": 999999, "write": 99999},
        "2:same": {"pid": 2, "name": "db", "read": 300, "write": 50},
    }
    assert rates(after, before, 2) == [
        {"pid": 2, "name": "db", "identity": "2:same", "read_bps": 100, "write_bps": 0}
    ]


def test_stuck_disk_reports_pending_without_invented_latency():
    disk = {
        "read_ios": 1,
        "write_ios": 2,
        "read_ms": 10,
        "write_ms": 20,
        "read_sectors": 2,
        "write_sectors": 4,
        "busy_ms": 0,
        "inflight": 3,
    }
    old = {"clock": 0, "disks": {"sda": disk}, "processes": {}, "groups": {}}
    new = {
        **old,
        "clock": 15,
        "at": "synthetic",
        "io_pressure": "full avg10=99",
        "memory_pressure": "full avg10=0",
        "disks": {"sda": {**disk, "busy_ms": 15000}},
    }
    row = report(new, old)["disks"]["sda"]
    assert row["await_ms"] is None and row["inflight"] == 3 and row["busy_percent"] == 100
    assert row["completed_reads"] == row["completed_writes"] == 0


def test_proc_names_with_spaces_and_blocked_stack(tmp_path):
    p = tmp_path / "123"
    p.mkdir()
    fields = ["D"] + ["0"] * 18 + ["987"]
    (p / "stat").write_text("123 (name with ) bracket) " + " ".join(fields))
    (p / "comm").write_text("database\n")
    (p / "io").write_text("read_bytes: 100\nwrite_bytes: 200\n")
    (p / "cgroup").write_text("0::/system.slice/db.service\n")
    (p / "wchan").write_text("io_schedule")
    (p / "stack").write_text("[<0>] io_schedule+0x0/0x1\n")
    result = processes(tmp_path)["123:987"]
    assert result["wait"] == "io_schedule" and result["group"] == "/system.slice/db.service"
    assert result["stack"] == ["io_schedule+0x0/0x1"]


def test_flush_latency_is_distinct_from_read_write_latency():
    disk = {
        "read_ios": 0,
        "write_ios": 0,
        "read_ms": 0,
        "write_ms": 0,
        "read_sectors": 0,
        "write_sectors": 0,
        "busy_ms": 0,
        "inflight": 0,
        "flush_ios": 1,
        "flush_ms": 10,
    }
    old = {"clock": 0, "disks": {"sda": disk}, "processes": {}, "groups": {}}
    new = {
        **old,
        "clock": 15,
        "at": "synthetic",
        "io_pressure": "",
        "memory_pressure": "",
        "disks": {"sda": {**disk, "flush_ios": 2, "flush_ms": 510}},
    }
    row = report(new, old)["disks"]["sda"]
    assert row["completed_flushes"] == 1 and row["flush_await_ms"] == 500
    assert row["await_ms"] is None


def test_discard_latency_does_not_become_write_or_flush_latency():
    disk = {
        "read_ios": 0,
        "write_ios": 0,
        "read_ms": 0,
        "write_ms": 0,
        "read_sectors": 0,
        "write_sectors": 0,
        "busy_ms": 0,
        "inflight": 0,
        "discard_ios": 2,
        "discard_sectors": 100,
        "discard_ms": 10,
    }
    old = {"clock": 0, "disks": {"sda": disk}, "processes": {}, "groups": {}}
    new = {
        **old,
        "clock": 10,
        "at": "synthetic",
        "io_pressure": "",
        "memory_pressure": "",
        "disks": {
            "sda": {
                **disk,
                "discard_ios": 4,
                "discard_sectors": 120,
                "discard_ms": 610,
            }
        },
    }
    row = report(new, old)["disks"]["sda"]
    assert row["completed_discards"] == 2
    assert row["discard_await_ms"] == 300
    assert row["discard_bps"] == 1024
    assert row["await_ms"] is None and row["flush_await_ms"] is None
    new["disks"]["sda"] = {**disk, "discard_ios": 0, "discard_ms": 0, "discard_sectors": 0}
    row = report(new, old)["disks"]["sda"]
    assert row["completed_discards"] == row["discard_bps"] == 0
    assert row["discard_await_ms"] is None
