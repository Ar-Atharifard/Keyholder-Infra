import datetime as dt
import json

import pytest

from scripts import psiphon_failover as failover


@pytest.mark.parametrize(
    ("standby_reply", "repaired_reply"), [(True, True), (False, False), (False, True)]
)
def test_failure_promotes_only_a_verified_exit_and_repairs_only_the_spare(
    tmp_path, monkeypatch, standby_reply, repaired_reply
):
    config = tmp_path / "helper.json"
    config.write_text(
        json.dumps(
            {
                "outbounds": [
                    {
                        "tag": "PSIPHON",
                        "settings": {"servers": [{"address": "127.0.0.1", "port": 29930}]},
                    }
                ]
            }
        )
    )
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps(
            {
                "checked_at": dt.datetime.now(dt.UTC).isoformat(),
                "kind": "delivery",
                "streak": 2,
            }
        )
    )
    monkeypatch.setattr(failover, "CONFIG", config)
    monkeypatch.setattr(failover, "PROMPT_STATUS", report)
    monkeypatch.setattr(failover, "STATE", tmp_path / "repair")
    promoted, restarted = [], []
    monkeypatch.setattr(failover, "wait_for_standby", lambda port: True)
    verdicts = iter(
        [
            "reply" if standby_reply else "region error",
            "region error",
            "reply" if repaired_reply else "region error",
        ]
    )
    monkeypatch.setattr(
        failover,
        "verify_standby",
        lambda standby, active, rejected: next(verdicts, "region error"),
    )
    monkeypatch.setattr(failover, "promote", lambda config, server, port: promoted.append(port))
    monkeypatch.setattr(failover, "systemctl", lambda *args: restarted.append(args))

    if standby_reply:
        failover.main()
    else:
        with pytest.raises(SystemExit, match="standby unavailable|awaits standby verification"):
            failover.main()

    assert promoted == ([29931] if standby_reply or repaired_reply else [])
    repaired_port = 29930 if standby_reply else 29931
    assert restarted == [("restart", f"keyholder-google-psiphon@{repaired_port}.service")] * (
        1 if standby_reply else 2
    )


def test_standby_skips_shared_and_recently_rejected_ip(tmp_path, monkeypatch):
    monkeypatch.setattr(failover, "STATE", tmp_path / "repair")
    addresses = {29930: "1.1.1.1", 29931: "1.1.1.1"}
    monkeypatch.setattr(failover, "exit_ip", addresses.__getitem__)
    prompts = []
    monkeypatch.setattr(failover, "probe", lambda port: prompts.append(port) or "region error")
    rejected = {}
    assert failover.verify_standby(29931, 29930, rejected) == "same exit as primary"
    addresses[29931] = "8.8.8.8"
    assert failover.verify_standby(29931, 29930, rejected) == "region error"
    assert failover.verify_standby(29931, 29930, rejected) == "recently rejected exit"
    assert prompts == [29931]


@pytest.mark.parametrize("unreachable", [True, False])
def test_promotion_checks_customer_or_helper(tmp_path, monkeypatch, unreachable):
    config = tmp_path / "helper.json"
    unit = tmp_path / "helper.service"
    server = {"port": 29930}
    document = {"outbounds": [{"settings": {"servers": [server]}}]}
    original_config = json.dumps(document)
    original_unit = "[Unit]\n" + "".join(
        f"{key}=keyholder-google-psiphon@29930.service\n" for key in ("Wants", "After")
    )
    config.write_text(original_config)
    unit.write_text(original_unit)
    config.chmod(0o640)
    monkeypatch.setattr(failover, "CONFIG", config)
    monkeypatch.setattr(failover, "UNIT", unit)
    monkeypatch.setattr(failover.subprocess, "run", lambda *args, **kwargs: None)
    restarts = []
    monkeypatch.setattr(failover, "systemctl", lambda *args: restarts.append(args))

    def failed_prompt(*, check):
        assert check and "29931" in config.read_text() and "29931" in unit.read_text()
        return "probe unavailable" if unreachable else "region error"

    monkeypatch.setattr(failover, "relay", failed_prompt)
    if unreachable:
        report = tmp_path / "report"
        monkeypatch.setattr(failover, "PROMPT_STATUS", report)
        monkeypatch.setattr(failover, "probe", lambda port: "reply" if port == 29943 else "")
        failover.promote(document, server, 29931)
        assert json.loads(report.read_text())["kind"] == "monitor"
        assert len(restarts) == 2
        return
    with pytest.raises(ValueError, match="Customer profile"):
        failover.promote(document, server, 29931)
    assert config.read_text() == original_config
    assert unit.read_text() == original_unit
    assert config.stat().st_mode & 0o777 == 0o640
    assert restarts == [("daemon-reload",), ("restart", failover.HELPER)] * 2


def test_retry_unconfirmed_prompt_without_restarting(tmp_path, monkeypatch):
    config = tmp_path / "helper.json"
    server = {"address": "127.0.0.1", "port": 29930}
    config.write_text(
        json.dumps({"outbounds": [{"tag": "PSIPHON", "settings": {"servers": [server]}}]})
    )
    monkeypatch.setattr(failover, "CONFIG", config)
    monkeypatch.setattr(failover, "STATE", tmp_path / "state")
    monkeypatch.setattr(failover, "PROMPT_STATUS", tmp_path / "report")
    monkeypatch.setattr(failover, "exit_ip", str)
    monkeypatch.setattr(failover, "google_https_ok", lambda: True)
    monkeypatch.setattr(failover.time, "sleep", lambda _: None)
    monkeypatch.setattr(failover, "systemctl", lambda *args: pytest.fail(str(args)))
    replies = iter(["Gemini error 1007", "reply", "Gemini error 1007", "Gemini error 1007"])
    monkeypatch.setattr(failover, "probe", lambda _: next(replies))
    failover.main()
    with pytest.raises(SystemExit, match="inconclusive"):
        failover.main()
    assert next(replies, None) is None
