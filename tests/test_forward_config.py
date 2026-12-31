import subprocess
from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.backhaul_probe import healthy
from scripts.domestic_config import add_backhaul_entry, add_entry
from scripts.forward_config import configurations
from tests.support import domestic_inputs as inputs


def test_forward_peers_use_vision_and_separate_public_private_keys() -> None:
    server, client = configurations(
        "2001:db8::1",
        "example.org",
        "identity",
        "private",
        "public",
        "abcd",
        {"user": "infra", "pass": "secret"},
        "2001:db8::2",
    )
    assert server["inbounds"][0]["streamSettings"]["realitySettings"]["privateKey"] == "private"
    outbound = client["outbounds"][0]
    assert outbound["streamSettings"]["realitySettings"]["publicKey"] == "public"
    assert "private" not in str(client)
    assert outbound["sendThrough"] == "2001:db8::2"
    assert outbound["settings"]["vnext"][0]["users"][0]["flow"] == "xtls-rprx-vision"
    assert client["inbounds"][0]["listen"] == "127.0.0.1"
    assert client["inbounds"][0]["settings"]["auth"] == "password"
    assert server["outbounds"][0]["settings"]["servers"][0]["address"] == "127.0.0.1"
    socket_policy = outbound["streamSettings"]["sockopt"]
    assert socket_policy == server["inbounds"][0]["streamSettings"]["sockopt"]
    assert socket_policy["tcpUserTimeout"] == 90000  # Milliseconds, not seconds.


def test_forward_profile_keeps_domestic_and_private_rules_before_foreign_ip_catchall() -> None:
    core, inbound, proxy = inputs()
    core = add_entry(core, inbound, proxy)
    second = deepcopy(inbound)
    second.update(tag="forward")
    second["streamSettings"]["sockopt"] = {"acceptProxyProtocol": True}
    proxy["tag"] = "FORWARD"
    before = deepcopy(core)
    result = add_backhaul_entry(core, second, "domestic", proxy)
    assert core == before
    rules = result["routing"]["rules"]
    assert all("forward" in rule["inboundTag"] for rule in rules[1:4])
    assert rules[1]["outboundTag"] == "BLOCK"
    assert rules[3]["outboundTag"] == "DIRECT"
    assert rules[-1] == {
        "type": "field",
        "inboundTag": ["forward"],
        "outboundTag": "FORWARD",
    }
    assert result["routing"]["domainStrategy"] == "IPOnDemand"
    assert rules[-1]["outboundTag"] == "FORWARD"


def test_probe_uses_certificate_verification_and_keeps_secrets_off_argv() -> None:
    with patch("scripts.backhaul_probe.subprocess.run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = "204"
        assert healthy(19987, {"user": "infra", "pass": "private-password"})
        args = run.call_args.args[0]
        assert "private-password" not in str(args)
        assert "--insecure" not in args
        assert run.call_args.kwargs["input"] == 'proxy-user = "infra:private-password"\n'


def test_http_errors_and_redirects_do_not_prove_connectivity() -> None:
    with patch("scripts.backhaul_probe.subprocess.run") as run:
        run.side_effect = [subprocess.CompletedProcess([], 0, code) for code in ("403", "302")]
        assert not healthy(19987, {"user": "a", "pass": "b"})


def test_probe_falls_back_and_rejects_unknown_port() -> None:
    with patch("scripts.backhaul_probe.subprocess.run") as run:
        run.return_value.returncode = 28
        assert not healthy(19987, {"user": "a", "pass": "b"})
        assert run.call_count == 2
    with pytest.raises(ValueError):
        healthy(22, {"user": "a", "pass": "b"})


def test_ipv4_backhaul_uses_ipv4_listener_and_compatible_source() -> None:
    server, client = configurations(
        "192.0.2.1",
        "example.org",
        "id",
        "private",
        "public",
        "abcd",
        {"user": "infra", "pass": "secret"},
        "192.0.2.2",
    )
    assert server["inbounds"][0]["listen"] == "0.0.0.0"
    assert client["outbounds"][0]["sendThrough"] == "192.0.2.2"
    with pytest.raises(ValueError, match="same address family"):
        configurations(
            "192.0.2.1",
            "example.org",
            "id",
            "private",
            "public",
            "abcd",
            {"user": "u", "pass": "p"},
            "2001:db8::2",
        )
