import pytest

from scripts.google_psiphon_policy import expand


@pytest.mark.parametrize("target", ["PSIPHON", "GOOGLE_EGRESS"])
def test_expansion_keeps_guards_and_youtube_precedence(target):
    guard = {"ip": ["geoip:private"], "outboundTag": "BLOCK"}
    youtube = {"domain": ["geosite:youtube"], "outboundTag": "BLOCK"}
    hosting = {
        "domain": ["domain:appspot.com", "domain:storage.googleapis.com"],
        "outboundTag": "DIRECT",
    }
    google = {
        "domain": ["geosite:google", "domain:googleapis.com"],
        "outboundTag": target,
        "network": "tcp",
    }
    udp = [{"domain": google["domain"], "network": "udp", "outboundTag": "BLOCK"}]
    if target == "PSIPHON":
        udp.clear()
    config = {"routing": {"rules": [guard, youtube, hosting, *udp, google]}}
    assert expand(config)["routing"]["rules"] == [guard, youtube, *udp, google]
    for rule in [*udp, google]:
        assert rule["domain"] == [
            "geosite:google",
            "domain:googleapis.com",
            "domain:appspot.com",
            "domain:storage.googleapis.com",
        ]
