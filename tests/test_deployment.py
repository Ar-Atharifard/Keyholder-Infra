import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import bootstrap_host
from scripts.migrate_peers import address, migrate


def test_bootstrap_rejects_udp_old_ssh_and_invalid_peer() -> None:
    for rule in [
        {"port": 22, "source": "any"},
        {"port": 443, "source": "any", "protocol": "udp"},
        {"port": 443, "source": "not-a-network"},
        {"port": 70000, "source": "any"},
    ]:
        with pytest.raises(ValueError):
            bootstrap_host.validate({"old_port": 22, "rules": [rule]})
    bootstrap_host.validate(
        {
            "old_port": 22,
            "rules": [
                {"port": 443, "source": "any"},
                {"port": 24432, "source": "2001:db8::1/128"},
            ],
        }
    )
    for source in ["any", "0.0.0.0/0", "::/0"]:
        with pytest.raises(ValueError, match="restricted"):
            bootstrap_host.validate(
                {
                    "old_port": 22,
                    "origin_ports": [443],
                    "rules": [{"port": 443, "source": source}],
                }
            )


@pytest.mark.parametrize("socket_active", [False, True])
def test_ssh_transition_retains_access_then_enforces_keys(
    tmp_path: Path, socket_active: bool
) -> None:
    (tmp_path / "sshd_config").write_text("Port 22\nInclude /etc/ssh/sshd_config.d/*.conf\n")
    (tmp_path / "sshd_config.d").mkdir()
    cloud = tmp_path / "sshd_config.d/50-cloud-init.conf"
    cloud.write_text("Port 22\nPasswordAuthentication yes\n")
    state = tmp_path / "checkpoint"
    state.mkdir()
    if socket_active:
        (state / "ssh-socket").touch()
    with (
        patch.object(bootstrap_host, "SSH", tmp_path),
        patch.object(bootstrap_host, "STATE", state),
        patch.object(bootstrap_host, "run") as run,
    ):
        bootstrap_host.ssh_config(False, 22)
        assert (tmp_path / "sshd_config").read_text().startswith("Port 22\nPort 2222\n")
        assert "Port 22" not in cloud.read_text()
        bootstrap_host.ssh_config(True, 22)
        text = (tmp_path / "sshd_config").read_text()
        assert text.startswith("Port 2222\nPermitRootLogin no\nPasswordAuthentication no\n")
        assert "AuthenticationMethods publickey\n" in text
        assert "X11Forwarding no\n" in text
        if socket_active:
            assert run.call_args_list[-3].args == ("/usr/sbin/sshd", "-t")
            assert run.call_args_list[-2].args == ("systemctl", "daemon-reload")
            assert run.call_args_list[-1].args == (
                "systemctl",
                "restart",
                "ssh.socket",
                "ssh.service",
            )
        else:
            assert run.call_args_list[-2].args == ("/usr/sbin/sshd", "-t")
            assert run.call_args_list[-1].args == ("systemctl", "reload", "ssh")
    cloud.write_text("Match User special\n PasswordAuthentication yes\n")
    with patch.object(bootstrap_host, "SSH", tmp_path), patch.object(bootstrap_host, "run"):
        with pytest.raises(ValueError):
            bootstrap_host.ssh_config(True, 22)


def test_peer_mapping_preserves_keys_and_non_endpoint_fields(tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    forward = etc / "keyholder-forward"
    forward.mkdir(parents=True)
    (forward / "client.json").write_text(
        json.dumps(
            {
                "address": "2001:db8::1",
                "sendThrough": "2001:db8::2",
                "privateKey": "2001:db8::1",
                "serverName": "example.org",
            }
        )
    )
    rathole = etc / "keyholder-rathole"
    rathole.mkdir()
    (rathole / "client.toml").write_text('remote_addr = "192.0.2.1:24430"\ntoken = "192.0.2.1"\n')
    gateway = etc / "haproxy"
    gateway.mkdir()
    (gateway / "haproxy.cfg").write_text("use_backend control if { src 192.0.2.1 }\n")
    mapping = {"192.0.2.1": "192.0.2.3", "2001:db8::1": "2001:db8::3"}
    migrate(tmp_path, mapping, "domestic")
    migrate(tmp_path, mapping, "domestic")  # Repeating a reviewed map is harmless.
    assert json.loads((forward / "client.json").read_text()) == {
        "address": "2001:db8::3",
        "sendThrough": "2001:db8::2",
        "privateKey": "2001:db8::1",
        "serverName": "example.org",
    }
    assert (rathole / "client.toml").read_text() == (
        'remote_addr = "192.0.2.3:24430"\ntoken = "192.0.2.1"\n'
    )
    assert "src 192.0.2.3" in (gateway / "haproxy.cfg").read_text()
    assert address("[2001:db8::1]:24432", mapping) == "[2001:db8::3]:24432"
    with pytest.raises(ValueError):
        migrate(tmp_path, {"192.0.2.1": "2001:db8::1"}, "domestic")


def test_foreign_mapping_updates_node_endpoint_not_user_identity(tmp_path: Path) -> None:
    database = tmp_path / "var/lib/marzban/db.sqlite3"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as db:
        db.executescript(
            "CREATE TABLE nodes(address TEXT); CREATE TABLE users(username TEXT);"
            "INSERT INTO nodes VALUES('192.0.2.1'); INSERT INTO users VALUES('OWNER');"
        )
    migrate(tmp_path, {"192.0.2.1": "192.0.2.2"}, "foreign")
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT address FROM nodes").fetchone() == ("192.0.2.2",)
        assert db.execute("SELECT username FROM users").fetchone() == ("OWNER",)


def test_ipv6_to_ipv4_migration_keeps_identities_and_removes_incompatible_source(
    tmp_path: Path,
) -> None:
    from scripts.migrate_peers import json_addresses, listeners

    mapping = {"2001:db8::1": "192.0.2.3"}
    assert address("[2001:db8::1]:24432", mapping) == "192.0.2.3:24432"
    outbound = {
        "sendThrough": "2001:db8::2",
        "settings": {"vnext": [{"address": "2001:db8::1"}]},
        "privateKey": "2001:db8::1",
    }
    changed = json_addresses(outbound, mapping)
    assert changed["settings"]["vnext"][0]["address"] == "192.0.2.3"
    assert "sendThrough" not in changed
    assert changed["privateKey"] == outbound["privateKey"]
    assert outbound["sendThrough"] == "2001:db8::2"
    assert json_addresses({"listen": "::", "queryStrategy": "UseIPv6"}, {}, False) == {
        "listen": "0.0.0.0",
        "queryStrategy": "UseIPv4",
    }
    assert json_addresses({"listen": "::1"}, {}, False) == {"listen": "::1"}
    for kind, text in [
        (
            "nginx",
            "server {\n listen 443 ssl;\n listen [::]:443 ssl;\n}\nserver {\n listen 443 ssl;\n}\n",
        ),
        (
            "haproxy",
            "frontend public\n bind 0.0.0.0:443\n bind [::]:443 v6only\n"
            "backend local\n server node 127.0.0.1:12091\n",
        ),
    ]:
        ipv4 = listeners(text, kind, False)
        assert "[::]" not in ipv4
        assert listeners(ipv4, kind, False) == ipv4
        dual = listeners(ipv4, kind, True)
        assert "[::]:443" in dual
        assert listeners(dual, kind, True) == dual
    with pytest.raises(ValueError, match="unmapped"):
        listeners("server {\n listen [2001:db8::99]:443 ssl;\n}\n", "nginx", False)


def test_foreign_ipv4_restore_maps_panel_hosts_and_runtime_listeners(tmp_path: Path) -> None:
    database = tmp_path / "var/lib/marzban/db.sqlite3"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as db:
        db.executescript(
            "CREATE TABLE hosts(address TEXT); CREATE TABLE users(username TEXT); "
            "INSERT INTO hosts VALUES('2001:db8::1'); INSERT INTO users VALUES('OWNER');"
        )
    core = database.parent / "xray_config.json"
    core.write_text(json.dumps({"inbounds": [{"listen": "::"}]}))
    gateway = tmp_path / "opt/braavos-gateway/nginx"
    gateway.mkdir(parents=True)
    (gateway / "nginx.conf").write_text("server {\n listen 443 ssl;\n listen [::]:443 ssl;\n}\n")
    migrate(tmp_path, {"2001:db8::1": "192.0.2.3"}, "foreign", ipv6=False)
    assert json.loads(core.read_text())["inbounds"][0]["listen"] == "0.0.0.0"
    assert "[::]" not in (gateway / "nginx.conf").read_text()
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT address FROM hosts").fetchone() == ("192.0.2.3",)
        assert db.execute("SELECT username FROM users").fetchone() == ("OWNER",)


def test_ipv4_mode_removes_unusable_dns_resolvers_and_ipv6_destination_selection() -> None:
    from scripts.migrate_peers import json_addresses

    original = {
        "dns": {
            "servers": ["2606:4700:4700::1111", "2001:4860:4860::8888", "8.8.8.8", "1.1.1.1"],
            "queryStrategy": "UseIP",
        },
        "outbounds": [{"protocol": "freedom", "tag": "DIRECT", "settings": {}}],
    }
    assert json_addresses(original, {}, ipv6=True) == original
    result = json_addresses(original, {}, ipv6=False)
    assert result["dns"] == {"servers": ["8.8.8.8", "1.1.1.1"], "queryStrategy": "UseIPv4"}
    assert result["outbounds"][0]["settings"]["domainStrategy"] == "UseIPv4"
    assert len(original["dns"]["servers"]) == 4
    dual_again = json_addresses(result, {}, ipv6=True)
    assert dual_again["dns"]["queryStrategy"] == "UseIP"
    assert dual_again["outbounds"][0]["settings"]["domainStrategy"] == "UseIP"
    with pytest.raises(ValueError, match="IPv4-capable DNS resolver"):
        json_addresses({"dns": {"servers": ["2606:4700:4700::1111"]}}, {}, ipv6=False)
