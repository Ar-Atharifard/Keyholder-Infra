import json
import time
from subprocess import CompletedProcess

import pytest

from scripts import gemini_monitor
from scripts.gemini_monitor import record, response_outcome
from scripts.monitor import gemini_alerts, load_config


def test_gemini_reply_requires_the_marker_in_a_model_candidate():
    marker = "CANARY-E5B1"

    def frame(candidates):
        response = [None, None, None, None, candidates, {"request": marker}]
        return ")]}'\n\n123\n" + json.dumps([["wrb.fr", None, json.dumps(response)]])

    assert response_outcome(frame([["id", [marker]]]), marker) == "reply"
    assert response_outcome('"BardErrorInfo",[1007]', marker) == "Gemini error 1007"
    assert response_outcome(frame([["id", ["different"]]]), marker) == "submission unconfirmed"
    assert response_outcome(frame([["id", [marker]]]) + '\n"BardErrorInfo",[1060]', marker) == (
        "region error"
    )


def test_gemini_alerts_distinguish_app_failure_probe_failure_and_recovery(tmp_path):
    state = tmp_path / "gemini.json"
    settings = tmp_path / "monitor.json"
    settings.touch(mode=0o600)
    settings.write_text(json.dumps({"gemini_status_file": str(state)}))
    config = load_config(settings)
    record("region error", state, samples=2)
    assert set(gemini_alerts(config, time.time())) == {"gemini:monitor"}
    record("reply timed out", state, samples=2)
    assert "gemini:delivery" in gemini_alerts(config, time.time())
    record("submission unconfirmed", state)
    record("probe unavailable", state)
    assert "gemini:monitor" in gemini_alerts(config, time.time())
    record("reply", state)
    assert not gemini_alerts(config, time.time())
    assert "gemini:monitor" in gemini_alerts(config, time.time() + 10801)


@pytest.mark.parametrize(
    ("statuses", "expected"), [(["204"], True), (["503", "204"], True), (["503", "503"], False)]
)
def test_google_https_check_stops_at_first_success(monkeypatch, statuses, expected):
    responses = iter(statuses)
    monkeypatch.setattr(
        gemini_monitor, "curl", lambda *args: CompletedProcess(args, 0, next(responses))
    )
    assert gemini_monitor.google_https_ok() is expected
    assert next(responses, None) is None
