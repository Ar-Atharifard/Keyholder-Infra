#!/usr/bin/python3
"""Map reviewed peer IPs in restored tunnel endpoints, without changing identities."""

import argparse
import ipaddress
import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def address(value: str, mapping: dict[str, str]) -> str:
    if value in mapping:
        return mapping[value]
    for old, new in mapping.items():
        prefix = f"[{old}]:" if ":" in old else old + ":"
        if value.startswith(prefix):
            return (f"[{new}]:" if ":" in new else new + ":") + value[len(prefix) :]
    return value


def json_addresses(value: Any, mapping: dict[str, str], ipv6: bool = True) -> Any:
    if isinstance(value, list):
        return [json_addresses(item, mapping, ipv6) for item in value]
    if isinstance(value, dict):
        result = {
            key: address(item, mapping)
            if key in {"address", "listen", "sendThrough"} and isinstance(item, str)
            else json_addresses(item, mapping, ipv6)
            for key, item in value.items()
        }
        if ipv6 and result.get("listen") == "0.0.0.0":
            result["listen"] = "::"
        if not ipv6:
            if result.get("listen") == "::":
                result["listen"] = "0.0.0.0"
            for key in ("domainStrategy", "queryStrategy"):
                if result.get(key) in ("UseIPv6", "ForceIPv6"):
                    result[key] = result[key].replace("IPv6", "IPv4")
        if ipv6 and isinstance(result.get("dns"), dict):
            if result["dns"].get("queryStrategy") in ("UseIPv4", "UseIPv6"):
                result["dns"]["queryStrategy"] = "UseIP"
        if ipv6 and result.get("protocol") == "freedom":
            if result.get("settings", {}).get("domainStrategy") in ("UseIPv4", "UseIPv6"):
                result["settings"]["domainStrategy"] = "UseIP"
        if not ipv6 and isinstance(result.get("dns"), dict):
            dns = result["dns"]
            servers = []
            for server in dns.get("servers", []):
                endpoint = server if isinstance(server, str) else server.get("address", "")
                host = urlsplit(endpoint).hostname if "://" in endpoint else endpoint.strip("[]")
                try:
                    address_value = ipaddress.ip_address(host or "")
                except ValueError:
                    address_value = None  # A hostname/localhost resolver supports IPv4.
                if address_value and address_value.version == 6 and not address_value.is_loopback:
                    continue
                servers.append(server)
            if dns.get("servers") and not servers:
                raise ValueError("Configure an IPv4-capable DNS resolver before removing IPv6")
            if "servers" in dns:
                dns["servers"] = servers
            dns["queryStrategy"] = "UseIPv4"
        if not ipv6 and result.get("protocol") == "freedom":
            result.setdefault("settings", {})["domainStrategy"] = "UseIPv4"
        # A dual-stack domestic host may now connect to an IPv4-only foreign host.
        # Let the kernel select the source instead of retaining an incompatible pin.
        peers = (
            result.get("settings", {}).get("vnext", [])
            if isinstance(result.get("settings"), dict)
            else []
        )
        if result.get("sendThrough") and peers:
            try:
                if (
                    ipaddress.ip_address(result["sendThrough"]).version
                    != ipaddress.ip_address(peers[0]["address"]).version
                ):
                    result.pop("sendThrough")
            except ValueError:
                pass  # Hostnames are not inferred to belong to one family.
        return result
    return value


def listeners(text: str, kind: str, ipv6: bool, mapping: dict[str, str] | None = None) -> str:
    """Adapt public listeners per server/frontend, preserving loopback bindings."""
    boundary = (
        r"(?m)(?=^\s*server\s*\{)" if kind == "nginx" else r"(?m)(?=^(?:frontend|listen|backend)\s)"
    )
    pattern = (
        r"(?m)^([ \t]*listen[ \t]+)([^;]+);"
        if kind == "nginx"
        else r"(?m)^([ \t]*bind[ \t]+)([^\n]+)"
    )
    sections = []
    for section in re.split(boundary, text):
        endpoints = [m[2].split()[0] for m in re.finditer(pattern, section)]

        def replace(match: re.Match[str], endpoints: list[str] = endpoints) -> str:
            prefix, arguments = match[1], match[2]
            endpoint, *options = arguments.split()
            ending = ";" if kind == "nginx" else ""
            if not ipv6 and endpoint.startswith("[") and not endpoint.startswith("[::1]:"):
                host = endpoint[1 : endpoint.index("]")]
                if host != "::" and host not in (mapping or {}):
                    raise ValueError("Review unmapped IPv6 listener before changing address family")
                port = endpoint.rsplit(":", 1)[-1]
                others = [address(item, mapping or {}) for item in endpoints if item != endpoint]
                mapped = address(endpoint, mapping or {})
                if port in others or "0.0.0.0:" + port in others or mapped in others:
                    return ""
                options = [
                    option
                    for option in options
                    if option != "v6only" and not option.startswith("ipv6only=")
                ]
                return (
                    prefix
                    + "0.0.0.0:"
                    + port
                    + (" " + " ".join(options) if options else "")
                    + ending
                )
            if ipv6 and (endpoint.isdigit() or endpoint.startswith("0.0.0.0:")):
                port = endpoint.rsplit(":", 1)[-1]
                if "[::]:" + port not in endpoints:
                    extra = " ".join(options + (["v6only"] if kind == "haproxy" else []))
                    return (
                        match[0]
                        + "\n"
                        + prefix
                        + "[::]:"
                        + port
                        + (" " + extra if extra else "")
                        + ending
                    )
            mapped = address(endpoint, mapping or {})
            if mapped != endpoint:
                return prefix + mapped + (" " + " ".join(options) if options else "") + ending
            return match[0]

        sections.append(re.sub(pattern, replace, section))
    return "".join(sections)


def migrate(root: Path, mapping: dict[str, str], role: str, ipv6: bool = True) -> None:
    for old, new in mapping.items():
        old_family, new_family = (
            ipaddress.ip_address(old).version,
            ipaddress.ip_address(new).version,
        )
        if old_family != new_family and (old_family, new_family) != (6, 4):
            raise ValueError("Only removal of IPv6 may fall back to IPv4")
    paths = [root / f"etc/keyholder-forward/{name}.json" for name in ["server", "client"]]
    if role == "foreign":
        paths.append(root / "etc/keyholder-foreign-exit/config.json")
    for path in paths:
        if path.exists():
            data = json_addresses(json.loads(path.read_text()), mapping, ipv6)
            path.write_text(json.dumps(data, indent=2) + "\n")
    for directory in ["keyholder-rathole", "keyholder-frp"]:
        for path in (root / "etc" / directory).glob("*.toml"):

            def replace(match: re.Match[str]) -> str:
                return match[1] + address(match[2], mapping) + match[3]

            pattern = (
                r'(?m)^(\s*(?:remote_addr|serverAddr|local_addr|bind_addr)\s*=\s*")([^"]+)(".*)$'
            )
            path.write_text(re.sub(pattern, replace, path.read_text()))
    if role == "domestic":
        path = root / "etc/haproxy/haproxy.cfg"
        text = path.read_text()
        for old, new in mapping.items():
            text = re.sub(r"(\bsrc\s+)" + re.escape(old) + r"(?=\s|\})", r"\g<1>" + new, text)
        path.write_text(listeners(text, "haproxy", ipv6, mapping))
    else:
        core = root / "var/lib/marzban/xray_config.json"
        if core.exists():
            core.write_text(
                json.dumps(json_addresses(json.loads(core.read_text()), mapping, ipv6), indent=2)
                + "\n"
            )
        nginx = root / "opt/braavos-gateway/nginx/nginx.conf"
        if nginx.exists():
            nginx.write_text(listeners(nginx.read_text(), "nginx", ipv6, mapping))
        path = root / "var/lib/marzban/db.sqlite3"
        mysql = root / "etc/keyholder/panel-database.json"
        if mysql.exists():
            if __package__:
                from scripts.mysql_database import literal, load_config, query
            else:
                from mysql_database import literal, load_config, query

            settings = load_config(mysql)
            for old, new in mapping.items():
                for table in ("nodes", "hosts"):
                    query(
                        settings,
                        f"UPDATE {table} SET address="
                        + literal(new)
                        + " WHERE address="
                        + literal(old),
                    )
        elif path.exists():
            with sqlite3.connect(path) as db:
                tables = {
                    row[0]
                    for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                for old, new in mapping.items():
                    if "nodes" in tables:
                        db.execute("UPDATE nodes SET address=? WHERE address=?", (new, old))
                    if "hosts" in tables:
                        db.execute("UPDATE hosts SET address=? WHERE address=?", (new, old))
        path = root / "etc/keyholder/domestic-monitor.ssh"
        if path.exists():
            text = path.read_text()
            for old, new in mapping.items():
                text = re.sub(
                    r"(?mi)^(\s*HostName\s+)" + re.escape(old) + r"\s*$",
                    r"\g<1>" + new,
                    text,
                )
            path.write_text(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/"))
    parser.add_argument("--role", choices=["foreign", "domestic"], required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--ipv4-only", action="store_true")
    args = parser.parse_args()
    try:
        migrate(args.root, json.loads(args.mapping.read_text()), args.role, ipv6=not args.ipv4_only)
    except (OSError, ValueError, sqlite3.Error):
        raise SystemExit("Peer mapping failed; inspect private restored endpoints.") from None
