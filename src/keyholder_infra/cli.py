#!/usr/bin/env python3
"""Manage Keyholder through SSH without exporting administrator credentials."""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import re
import secrets
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

from keyholder_admin import cli as public_cli
from keyholder_admin.cli import CLIError, operator_config
from keyholder_admin.cli import KeyholderParser as KeyholderParser
from keyholder_admin.cli import remote_path as remote_path

COMMAND_HELP = {
    **public_cli.COMMAND_HELP,
    **{
        "tls-configure": "Configure automatic public HTTPS certificates with a private DNS token.",
        "tls-status": "Show public certificate readiness and renewal service state.",
        "tls-issue": "Start certificate issuance or retry automatic renewal.",
        "init-config": "Create a new mode-0600 environment template without overwriting files.",
        "status": "Show container state and the deployed API revision.",
        "health": "Check Keyholder's authenticated application health endpoint.",
        "doctor": "Audit database revision, token vault, mappings, links and upstream inventory.",
        "backup": "Create a root-only recovery snapshot of Keyholder, Marzban and configuration.",
        "monitor-status": "Read the most recent host-monitor result without running checks.",
        "system-metrics": "Read live memory, CPU, disk, uptime and network metrics.",
        "monitor-control": "Manage notification acknowledgement, silences and disabled rules.",
        "monitor-run": "Run host, service and customer checks now without sending notifications.",
        "alerts-configure": "Configure the Telegram alert bot interactively and privately.",
        "alerts-status": "Show alert delivery, timer and heartbeat configuration status.",
        "alerts-test": "Send a test message through the configured Telegram alert bot.",
        "heartbeat-configure": "Configure an external Better Stack heartbeat interactively.",
        "heartbeat-test": "Send a test ping to the configured external heartbeat.",
        "management-bot-configure": "Configure and enable the allowlisted Telegram management bot.",
        "management-bot-status": "Show whether the management bot is configured and running.",
        "management-bot-test": "Send a test message through the management bot.",
        "personal-dnstt": "Export the owner-only DNSTT desktop profile privately.",
        "personal-masque": "Run a local administrator-only MASQUE/HTTP2 recovery proxy.",
        "panel": "Open the private Marzban panel through a local SSH tunnel.",
        "panel-url": "Show or privately save the legacy prepared panel bookmark.",
    },
}

GROUP_HELP = {
    **public_cli.GROUP_HELP,
    **{
        "tls": "Manage public HTTPS certificate issuance and renewal.",
        "config": "Initialize local configuration files.",
        "system": "Inspect and protect the Keyholder deployment.",
        "monitor": "Inspect or run local monitoring checks.",
        "alert-bot": "Configure Telegram operational alerts.",
        "heartbeat": "Configure external whole-host outage detection.",
        "management-bot": "Configure the private Telegram management interface.",
        "panel": "Access the private upstream administration panel.",
        "personal": "Access owner-only tools outside customer subscriptions.",
    },
}

from keyholder_admin import billing_cli  # noqa: E402

GROUP_HELP.update(billing_cli.GROUP_HELP)

LEGACY_COMMANDS = {
    **public_cli.LEGACY_COMMANDS,
    **{
        "init-config": ("config", "init"),
        "status": ("system", "status"),
        "health": ("system", "health"),
        "doctor": ("system", "doctor"),
        "backup": ("system", "backup"),
        "monitor-status": ("monitor", "status"),
        "monitor-run": ("monitor", "run"),
        "alerts-configure": ("alert-bot", "configure"),
        "alerts-status": ("alert-bot", "status"),
        "alerts-test": ("alert-bot", "test"),
        "heartbeat-configure": ("heartbeat", "configure"),
        "heartbeat-test": ("heartbeat", "test"),
        "management-bot-configure": ("management-bot", "configure"),
        "management-bot-status": ("management-bot", "status"),
        "management-bot-test": ("management-bot", "test"),
        "panel": ("panel", "open"),
        "panel-url": ("panel", "url"),
    },
}


def normalize_argv(argv: list[str]) -> list[str]:
    return public_cli.normalize_argv(argv, aliases=LEGACY_COMMANDS)


def add_private_parsers(public_group: Any, public_leaf: Any) -> None:
    def group(name: str) -> Any:
        return public_group(name, GROUP_HELP[name])

    def leaf(
        resource: str, actions: Any, action: str, operation: str, description: str | None = None
    ) -> Any:
        return public_leaf(
            resource, actions, action, operation, description or COMMAND_HELP[operation]
        )

    _, config = group("config")
    initialize = leaf("config", config, "init", "init-config")
    initialize.add_argument("--output", type=Path, default=Path(".env"), help="New file path")

    _, system = group("system")
    for action in ["status", "health", "doctor", "backup"]:
        leaf("system", system, action, action)

    leaf("system", system, "metrics", "system-metrics")

    _, tls = group("tls")
    tls_configure = leaf("tls", tls, "configure", "tls-configure")
    tls_configure.add_argument("domain", help="Existing public subscription hostname")
    tls_configure.add_argument("--email", required=True, help="Certificate renewal contact email")
    leaf("tls", tls, "status", "tls-status")
    leaf("tls", tls, "issue", "tls-issue")

    _, monitor = group("monitor")
    leaf("monitor", monitor, "status", "monitor-status")
    leaf("monitor", monitor, "run", "monitor-run")
    for action, description in {
        "controls": "List alert rules, incidents and notification controls.",
        "ack": "Acknowledge the current occurrence and stop its reminders.",
        "unack": "Remove acknowledgement of one alert key.",
        "silence": "Temporarily mute one alert key for at most 168 hours.",
        "unsilence": "Remove temporary silence from one alert key.",
        "rule-disable": "Disable a notification rule with explicit confirmation.",
        "rule-enable": "Enable notifications for one rule again.",
    }.items():
        item = leaf("monitor", monitor, action, "monitor-control", description)
        item.set_defaults(control_action="list" if action == "controls" else action)
        if action != "controls":
            item.add_argument("target", help="Exact alert key, or rule ID for rule actions")
        if action == "silence":
            item.add_argument(
                "--hours",
                type=float,
                default=24,
                help="Duration, greater than 0 and at most 168 hours",
            )
        if action == "rule-disable":
            item.add_argument("--confirm", action="store_true", dest="confirmed")

    _, alert_bot = group("alert-bot")
    leaf("alert-bot", alert_bot, "configure", "alerts-configure")
    leaf("alert-bot", alert_bot, "status", "alerts-status")
    leaf("alert-bot", alert_bot, "test", "alerts-test")

    _, heartbeat = group("heartbeat")
    leaf("heartbeat", heartbeat, "configure", "heartbeat-configure")
    leaf("heartbeat", heartbeat, "test", "heartbeat-test")

    _, management_bot = group("management-bot")
    leaf("management-bot", management_bot, "configure", "management-bot-configure")
    leaf("management-bot", management_bot, "status", "management-bot-status")
    leaf("management-bot", management_bot, "test", "management-bot-test")

    _, personal = group("personal")
    masque = leaf("personal", personal, "masque", "personal-masque")
    masque.add_argument(
        "--binary",
        type=Path,
        default=operator_config().get("aether_binary"),
        help="Verified Aether executable (or configure aether_binary)",
    )
    masque.add_argument(
        "--state",
        type=Path,
        default=operator_config().get("masque_state"),
        help="Private identity directory (default: user data directory)",
    )
    masque.add_argument(
        "--port",
        type=int,
        default=int(operator_config().get("masque_port", "1819")),
        help="Loopback SOCKS port",
    )
    masque.add_argument("--ipv6", action="store_true", help="Use IPv6 instead of IPv4")
    masque.add_argument("--no-fragment", action="store_true", help="Try ordinary HTTP2 TLS")
    masque.add_argument(
        "--scan",
        choices=["turbo", "balanced", "thorough", "stealth", "ironclad"],
        default="balanced",
        help="Endpoint scan strategy (default: balanced)",
    )
    masque.add_argument(
        "--fresh", action="store_true", help="Scan instead of reusing a saved endpoint"
    )
    masque.add_argument("--register", action="store_true", help="Register WARP keys and exit")
    masque.add_argument("--register-proxy", help="Use a working loopback proxy only for --register")
    dnstt = leaf("personal", personal, "dnstt", "personal-dnstt")
    dnstt.add_argument(
        "--save-link", type=Path, required=True, help="New private profile JSON file"
    )

    _, panel_commands = group("panel")
    panel = leaf("panel", panel_commands, "open", "panel")
    panel.add_argument(
        "--port",
        type=int,
        default=int(operator_config().get("panel_port", "28080")),
        help="Local tunnel port",
    )
    panel.add_argument(
        "--no-browser", action="store_true", help="Print URL without opening browser"
    )
    bookmark = leaf("panel", panel_commands, "url", "panel-url")
    bookmark.add_argument("--save-link", type=Path, help="New private JSON file")


def parser() -> KeyholderParser:
    return public_cli.parser(extend=add_private_parsers)


def run_panel(args: argparse.Namespace) -> int:
    if not 1024 <= args.port <= 65535:
        raise CLIError("Choose a local port between 1024 and 65535.")
    command = [
        *ssh_command(),
        "-o",
        "BatchMode=yes",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=15",
        "-N",
        "-L",
        f"127.0.0.1:{args.port}:{operator_config().get('panel_target', '127.0.0.1:8000')}",
        args.host,
    ]
    process = subprocess.Popen(command)
    url = f"http://127.0.0.1:{args.port}" + operator_config().get("panel_path", "/dashboard/")
    try:
        import time

        time.sleep(1)
        if process.poll() is not None:
            raise CLIError("Panel tunnel failed; check SSH access or choose another local port.")
        print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        print("Keep this terminal open. Press Ctrl+C to close the tunnel.", flush=True)
        return process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


# Shared transport and presentation stay owned by the public package.
from keyholder_admin.cli import (  # noqa: E402,F811
    CLIError,
    display,
    request,
    ssh_command,
)


def pick_inbounds(args: argparse.Namespace) -> int:
    from keyholder_admin.cli import pick_inbounds as public_picker

    return public_picker(args, request_handler=request)


def main(argv: list[str] | None = None) -> int:
    supplied = list(sys.argv[1:] if argv is None else argv)
    args = parser().parse_args(normalize_argv(supplied))
    private_resources = {
        "config",
        "system",
        "tls",
        "monitor",
        "alert-bot",
        "heartbeat",
        "management-bot",
        "personal",
        "panel",
    }
    if args.resource not in private_resources:
        return public_cli.main(supplied, parser_factory=parser, request_handler=request)
    p = parser()
    if args.operation == "personal-masque":
        from keyholder_infra.personal import run_masque

        if args.local or args.json:
            p.error("MASQUE runs interactively on your workstation, without --local/--json.")
        try:
            return run_masque(
                args.binary,
                args.state,
                args.port,
                args.ipv6,
                args.no_fragment,
                scan=args.scan,
                fresh=args.fresh,
                register=args.register,
                register_proxy=args.register_proxy,
            )
        except (OSError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 1
    if args.operation == "init-config":
        contents = (
            "KEYHOLDER_ADMIN_KEY=" + secrets.token_urlsafe(48) + "\n"
            "KEYHOLDER_TOKEN_ENCRYPTION_KEY="
            + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
            + "\n"
            "KEYHOLDER_DATABASE_URL=sqlite:///./data/keyholder.db\n"
            "KEYHOLDER_PUBLIC_BASE_URL=https://subscription.example.invalid\n"
            "KEYHOLDER_MARZBAN_URL=http://127.0.0.1:8000\n"
            "KEYHOLDER_PROFILE_SOURCE=upstream\n"
        )
        try:
            init_fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(init_fd, "w") as file:
                file.write(contents)
            print("Private environment created. Set your public URL and upstream credentials.")
            return 0
        except OSError:
            print(
                "Configuration creation failed; existing files are never overwritten.",
                file=sys.stderr,
            )
            return 1
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.host):
        p.error("Use an SSH alias without options, credentials or shell expressions.")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.backend_id):
        p.error("Invalid backend ID.")
    if args.local and (os.geteuid() != 0 or args.operation == "panel"):
        p.error("--local is for root on the VPS; panel forwarding runs on the workstation.")
    secret = args.operation in {
        "create",
        "user-create",
        "link",
        "config",
        "rotate-token",
        "panel-url",
        "personal-dnstt",
    }
    destination = getattr(args, "save_link", None)
    if secret and not destination and (not sys.stdout.isatty() or args.json):
        p.error("Links require an interactive terminal or explicit --save-link private file.")
    fd = None
    try:
        if args.operation == "panel":
            return run_panel(args)
        if destination:
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        payload = {
            "operation": args.operation,
            "args": {
                k: v
                for k, v in vars(args).items()
                if k
                not in {
                    "operation",
                    "resource",
                    "action",
                    "command",
                    "host",
                    "json",
                    "save_link",
                    "local",
                    "info",
                }
            },
        }
        if args.operation == "tls-configure":
            if not sys.stdin.isatty():
                p.error("TLS configuration requires an interactive terminal.")
            payload["args"]["token"] = getpass.getpass("Scoped Cloudflare DNS API token: ")
        if args.operation == "alerts-configure":
            if not sys.stdin.isatty():
                p.error("Telegram configuration requires an interactive terminal.")
            payload["args"]["bot_token"] = getpass.getpass("Alert bot token: ")
            input("Send /start to the alert bot in a private chat, then press Enter here: ")
            payload["args"]["chat_id"] = ""
        if args.operation == "heartbeat-configure":
            if not sys.stdin.isatty():
                p.error("Heartbeat configuration requires an interactive terminal.")
            payload["args"]["heartbeat_url"] = getpass.getpass("Better Stack heartbeat URL: ")
        if args.operation == "management-bot-configure":
            if not sys.stdin.isatty():
                p.error("Management bot configuration requires an interactive terminal.")
            payload["args"]["bot_token"] = getpass.getpass("Management bot token: ")
            input("Send /start to the management bot in a private chat, then press Enter here: ")
            payload["args"]["chat_id"] = ""
        result = (
            request(args.host, payload, local=True) if args.local else request(args.host, payload)
        )["result"]
        if secret:
            if args.operation == "config":
                credentials = result
            elif args.operation == "personal-dnstt":
                credentials = result
            elif args.operation == "panel-url":
                credentials = {"panel_url": result["panel_url"], "active": result["active"]}
            else:
                credentials = {
                    "customer_id": result["customer"]["id"],
                    "subscription_url": result["subscription_url"],
                }
            if getattr(args, "info", False):
                credentials["usage_url"] = result["subscription_url"] + "?format=info"
            if fd is not None:
                with os.fdopen(fd, "w") as file:
                    fd = None
                    file.write(json.dumps(credentials, indent=2) + "\n")
                    file.flush()
                    os.fsync(file.fileno())
                print("Private link file saved. Keep it in secure storage.")
            elif args.operation == "config":
                print("Configuration:", result["name"])
                print("URI:", result["config_uri"])
            elif args.operation == "panel-url":
                print("Panel URL:", result["panel_url"])
                if not result["active"]:
                    print("Prepared only: public access is not active yet.")
            else:
                print("Customer ID:", result["customer"]["id"])
                if getattr(args, "info", False):
                    print("Usage URL:", credentials["usage_url"])
                else:
                    print("Subscription URL:", result["subscription_url"])
                print(
                    "Retrieve this same link later with keyholder link USER; rotation is explicit."
                )
        else:
            display(result, args.json)
        if args.operation in {"doctor", "monitor-run", "monitor-status"} and not result.get(
            "healthy", False
        ):
            return 1
        return 0
    except CLIError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        # A create/rotation may have succeeded even if its response was lost.
        print(
            "Operation failed. Check SSH, customer state and output permissions before retrying.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        if fd is not None:
            os.close(fd)
            assert destination is not None
            destination.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
