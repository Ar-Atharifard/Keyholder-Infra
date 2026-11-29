#!/usr/bin/env python3
"""Small allowlisted Telegram management client for the host dispatcher."""

from __future__ import annotations

import json
import logging
import math
import os
import queue
import re
import secrets
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keyholder_admin import checkout_admin
from keyholder_admin.management_bot import (
    authorized as authorized,
)
from keyholder_admin.management_bot import (
    days as days,
)
from keyholder_admin.management_bot import (
    number as number,
)
from keyholder_admin.management_bot import (
    parse_options as parse_options,
)
from keyholder_admin.management_bot import (
    private_state as private_state,
)
from keyholder_admin.management_bot import (
    profile_label as profile_label,
)
from keyholder_admin.management_bot import (
    profile_summary as profile_summary,
)
from keyholder_admin.management_bot import (
    redact as redact,
)
from keyholder_admin.management_bot import (
    save_state as save_state,
)

MAX_MESSAGE = 3500
SEND_LOCK = threading.Lock()
LAST_SEND = 0.0
TOKEN_PATTERN = re.compile(r"[0-9]{6,15}:[A-Za-z0-9_-]{30,100}")
BOT_COMMANDS = [
    {"command": "help", "description": "Show the management command reference"},
    {"command": "metrics", "description": "Show RAM, CPU, swap, storage and uptime"},
    {"command": "status", "description": "Show production container status"},
    {"command": "doctor", "description": "Run the complete Keyholder audit"},
    {"command": "monitor", "description": "Show the latest monitoring result"},
    {"command": "alerts", "description": "Show alert bot and timer status"},
    {"command": "customers", "description": "List active customers"},
    {"command": "directory", "description": "Usernames and names only; optional search"},
    {"command": "inbounds", "description": "List all inbounds; add USER to edit a selection"},
    {"command": "users", "description": "List Marzban users"},
    {"command": "link", "description": "Retrieve an existing subscription URL privately"},
    {"command": "configs", "description": "List a customer's connection configurations"},
    {"command": "config", "description": "Retrieve one configuration URI by ID"},
    {"command": "cancel", "description": "Cancel a pending destructive operation"},
    {"command": "checkout", "description": "Link customers and review Telegram payments"},
]


if TYPE_CHECKING or __package__:
    from keyholder_admin.operator_output import render as readable_result

    from scripts import billing_bot
    from scripts.component_config import settings as component_settings
else:
    import billing_bot
    from component_config import settings as component_settings
    from operator_output import render as readable_result


OPTIONS = component_settings(
    "management_bot",
    {
        "telegram_api_base": "https://api.telegram.org",
        "poll_http_timeout_seconds": 35,
        "request_timeout_seconds": 10,
        "poll_timeout_seconds": 25,
        "dispatch_timeout_seconds": 70,
        "queue_size": 4,
        "poll_batch_size": 10,
        "command_max_age_seconds": 300,
        "confirmation_seconds": 300,
        "send_interval_seconds": 1.05,
        "retry_max_delay_seconds": 30,
        "retry_max_exponent": 5,
    },
)
CONFIRM_SECONDS = OPTIONS["confirmation_seconds"]


def telegram(token: str, method: str, values: dict[str, str]) -> dict[str, Any]:
    data = urllib.parse.urlencode(values).encode()
    request = urllib.request.Request(
        f"{OPTIONS['telegram_api_base'].rstrip('/')}/bot{token}/{method}", data=data, method="POST"
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(
            request,
            timeout=OPTIONS["poll_http_timeout_seconds"]
            if method == "getUpdates"
            else OPTIONS["request_timeout_seconds"],
        ) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code != 429 or method != "sendMessage":
            raise
        payload = json.load(error)
        delay = float(payload.get("parameters", {}).get("retry_after", 1))
        if not math.isfinite(delay) or delay < 0 or delay > 30:
            raise ValueError("Telegram rate limit requires a later retry") from None
        time.sleep(delay + 0.1)
        with opener.open(request, timeout=OPTIONS["request_timeout_seconds"]) as response:
            payload = json.load(response)
    if not payload.get("ok"):
        raise RuntimeError("Telegram request failed")
    return payload  # type: ignore[no-any-return]


def dispatch(operation: str, args: dict[str, Any]) -> Any:
    dispatcher = os.getenv(
        "KEYHOLDER_MANAGEMENT_DISPATCHER", "/usr/local/lib/keyholder-admin/host.py"
    )
    payload = json.dumps({"operation": operation, "args": args}).encode()
    result = subprocess.run(
        ["/usr/bin/python3", dispatcher],
        input=payload,
        capture_output=True,
        timeout=OPTIONS["dispatch_timeout_seconds"],
        check=False,
    )
    try:
        envelope = json.loads(result.stdout)
    except ValueError:
        raise ValueError("Administration request failed") from None
    if not envelope.get("ok"):
        code = envelope.get("code")
        reason = code if code in {"operation_timeout", "internal_error"} else "operation_failed"
        logging.warning("Management dispatch failed: operation=%s reason=%s", operation, reason)
        raise ValueError(str(envelope.get("error", "Administration request failed")))
    return envelope["result"]


def help_text() -> str:
    return """Keyholder management

Inspect
/help — This reference; /start does the same.
/ping — Check that the bot responds.
/metrics — CPU, RAM, swap, disk and uptime.
/status — Container status.
/health — API/database connectivity.
/doctor — Database integrity and integration checks.
/monitor — Latest monitoring results.
/runmonitor — Run checks now without sending alerts.
/alerts — Alert bot and timer status.
/backends — Configured panel/provider namespaces.
/billinghelp — Payments and receipts.
/checkout help — Link customers and review Telegram orders.

Customers and links
/users — Marzban accounts, quotas and selections.
/customers [PAGE] [SEARCH] — Customer details; search username/name.
/directory [PAGE] [SEARCH] — Only usernames and private names.
/history [PAGE] — Include revoked registrations.
/show SELECTOR — Customer identity and panel mapping.
/check SELECTOR — Check upstream profile availability.
/usage USER — Plan and traffic counters.
/link SELECTOR — Existing permanent subscription URL.
/configs SELECTOR — List individual configurations and IDs.
/config SELECTOR CONFIG_ID — Retrieve one configuration link.

Inbounds
/inbounds — ALL available inbounds, numbered; [x] marks defaults.
/inbounds USER — Open that user's selection picker.
/select 1,3,5 — Preview a replacement; all/default also work.
Numbers refer to the current list. Defaults apply to future CLI/bot users.

Manage
/create USER quota=20 days=30 inbounds=default — Create panel user and subscription.
Use inbounds=all or 1,3 instead; omitted means default. Zero quota/days = unlimited.
/attach USER — Register an existing panel account; reuse its URL.
Create/attach accept name="Full Name", telegram=@id and phone=+number.
/update USER quota=GB days=N status=active|disabled — Change panel plan/status.
/identity SELECTOR name="Full Name" telegram=@id phone=+number — Edit private identity.
/rename SELECTOR name="Full Name" — Change private name, not panel username.
/setinbounds USER protocol=vless tags=TAG1,TAG2 — Advanced single-protocol selection.
/enable SELECTOR — Resume subscription delivery.
/disable SELECTOR — Pause delivery; downloaded proxies remain usable.
/sync — Register missing panel accounts in Keyholder.
/backup — Make a private local database snapshot.
/resetusage USER — Reset used traffic to zero; confirmation required.
/remap SELECTOR username=NEW — Change panel mapping, keep subscription URL.
/revoke SELECTOR — Permanently revoke subscription delivery.
/rotate SELECTOR — Replace subscription token; old URL stops working.
/confirm CODE — Apply the pending operation within five minutes.
/cancel — Cancel a pending operation or picker.

Alerts
/alertcontrols — Inspect incidents and overrides.
/ack KEY — Acknowledge an alert; does not fix its cause.
/unack KEY — Remove acknowledgement.
/silence KEY hours=24 — Temporarily mute one incident (maximum 168 hours).
/unsilence KEY — Remove that incident's mute.
/rule_disable RULE — Disable a rule; confirmation required.
/rule_enable RULE — Re-enable a rule.

USER = panel username. SELECTOR also accepts quoted private name, ID, phone or Telegram.

Links contain credentials. Retrieve them only in this private administrator chat."""


def planned(command: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"operation": command, "args": args, "expires": time.time() + CONFIRM_SECONDS}


def operational_command(text: str, state: dict[str, Any]) -> str:
    if len(text) > 2048:
        raise ValueError("Command exceeds 2048 characters")
    try:
        words = shlex.split(text, posix=True)
    except ValueError:
        raise ValueError("Invalid quoting") from None
    if not words or not words[0].startswith("/"):
        return help_text()
    name = words.pop(0).split("@", 1)[0].removeprefix("/").lower()
    if name in {"start", "help"}:
        return help_text()
    simple = {
        "metrics": "system-metrics",
        "backends": "backends",
        "status": "status",
        "health": "health",
        "doctor": "doctor",
        "monitor": "monitor-status",
        "runmonitor": "monitor-run",
        "alerts": "alerts-status",
        "users": "users",
        "sync": "sync",
        "backup": "backup",
    }
    if name in simple:
        if words:
            raise ValueError("This command takes no arguments")
        result = dispatch(simple[name], {})
    elif name in {
        "alertcontrols",
        "ack",
        "unack",
        "silence",
        "unsilence",
        "rule_enable",
        "rule_disable",
    }:
        positional, options = parse_options(words)
        action = {
            "alertcontrols": "list",
            "rule_enable": "rule-enable",
            "rule_disable": "rule-disable",
        }.get(name, name)
        if name == "alertcontrols":
            if words:
                raise ValueError("Usage: /alertcontrols")
        elif len(positional) != 1 or options.keys() - ({"hours"} if name == "silence" else set()):
            raise ValueError(f"Usage: /{name} TARGET" + (" hours=24" if name == "silence" else ""))
        args: dict[str, Any] = {
            "control_action": action,
            "target": positional[0] if positional else "",
        }
        if name == "silence":
            duration = number(options.get("hours", "24"), "hours")
            if not 0 < duration <= 168:
                raise ValueError("hours must be greater than 0 and at most 168")
            args["hours"] = duration
        if name == "rule_disable":
            args["confirmed"] = True
            code = secrets.token_hex(3)
            state["pending"] = {"code": code, **planned("monitor-control", args)}
            return f"Confirm within five minutes with /confirm {code}"
        result = dispatch("monitor-control", args)
    elif name == "confirm":
        pending = state.pop("pending", None)
        if (
            len(words) != 1
            or not isinstance(pending, dict)
            or not secrets.compare_digest(str(pending.get("code", "")), words[0])
            or float(pending.get("expires", 0)) < time.time()
        ):
            raise ValueError("Confirmation is invalid or expired")
        result = dispatch(str(pending["operation"]), dict(pending["args"]))
        if pending["operation"] == "user-inbounds":
            state.pop("picker", None)
    else:
        raise ValueError("Unknown command; use /help")
    return readable_result(redact(result))


def command(text: str, state: dict[str, Any]) -> str:
    from keyholder_admin import management_bot as public

    name = text.split()[0].split("@")[0].lstrip("/") if text.split() else ""
    operational = {
        "help",
        "start",
        "metrics",
        "status",
        "health",
        "doctor",
        "monitor",
        "runmonitor",
        "alerts",
        "backup",
        "alertcontrols",
        "ack",
        "unack",
        "silence",
        "unsilence",
        "rule_enable",
        "rule_disable",
        "confirm",
    }
    if name == "confirm" and str(state.get("pending", {}).get("operation", "")).startswith("sale-"):
        return public.command(text, state, dispatch_request=dispatch)
    if name in operational:
        return operational_command(text, state)
    return public.command(text, state, dispatch_request=dispatch)


def send_reply(token: str, admin_id: int, text: str) -> None:
    # Telegram limits text length; never silently discard the end of a result.
    pages = [text[i : i + MAX_MESSAGE] for i in range(0, len(text), MAX_MESSAGE)] or ["Done."]
    if len(pages) > 8:
        pages = pages[:7] + [
            "Result too large. Use /customers PAGE, /history PAGE "
            "or the SSH CLI for the full inventory."
        ]
    global LAST_SEND
    for page in pages:
        with SEND_LOCK:
            delay = OPTIONS["send_interval_seconds"] - (time.monotonic() - LAST_SEND)
            if delay > 0:
                time.sleep(delay)
            try:
                telegram(
                    token,
                    "sendMessage",
                    {
                        "chat_id": str(admin_id),
                        "text": page,
                        "disable_web_page_preview": "true",
                    },
                )
            finally:
                LAST_SEND = time.monotonic()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("KEYHOLDER_MANAGEMENT_BOT_TOKEN", "")
    administrator = os.environ.get("KEYHOLDER_MANAGEMENT_ADMIN_ID", "")
    if not TOKEN_PATTERN.fullmatch(token) or not re.fullmatch(r"[0-9]{5,20}", administrator):
        raise SystemExit("Invalid management bot configuration")
    admin_id = int(administrator)
    checkout = (
        checkout_admin.OwnerCheckout(token, admin_id, dispatch, telegram)
        if os.getenv("KEYHOLDER_MANAGEMENT_CHECKOUT", "").lower() == "true"
        else None
    )
    path = Path(
        os.getenv("KEYHOLDER_MANAGEMENT_STATE", "/var/lib/keyholder-management-bot/state.json")
    )
    state = private_state(path)
    state_lock = threading.Lock()
    work: queue.Queue[tuple[Any, float]] = queue.Queue(maxsize=OPTIONS["queue_size"])

    def process() -> None:
        while True:
            text, created_at = work.get()
            started = time.monotonic()
            with state_lock:
                local = {
                    key: state[key]
                    for key in ("pending", "picker", "receipt_upload", "sale_draft")
                    if key in state
                }
            try:
                if time.time() - created_at > OPTIONS["command_max_age_seconds"]:
                    raise ValueError("Queued command expired; send it again")
                if checkout and checkout.handle(text):
                    reply = None
                elif isinstance(text, dict):
                    reply = billing_bot.receive(
                        token,
                        text,
                        local,
                        telegram,
                        dispatch,
                        OPTIONS["telegram_api_base"],
                        readable_result,
                    )
                else:
                    reply = command(text, local)
            except ValueError as error:
                reply = f"Error: {error}"
            except Exception as error:
                logging.warning("Command execution failed: %s", type(error).__name__)
                reply = "Operation failed or timed out. Check state before retrying a change."
            with state_lock:
                for key in ("pending", "picker", "receipt_upload", "sale_draft"):
                    state.pop(key, None)
                    if key in local:
                        state[key] = local[key]
                save_state(path, state)
            logging.info("Command completed in %.2fs", time.monotonic() - started)
            try:
                if reply is not None:
                    send_reply(token, admin_id, reply)
            except Exception as error:
                logging.warning(
                    "Reply delivery failed: %s; command will not be replayed", type(error).__name__
                )
            finally:
                work.task_done()

    worker = threading.Thread(target=process, name="bot-commands", daemon=True)
    worker.start()
    if checkout:
        checkout.start_notices()
    try:
        telegram(token, "setMyCommands", {"commands": json.dumps(BOT_COMMANDS)})
    except Exception as error:
        logging.warning("Menu registration failed: %s", type(error).__name__)
    failures = 0
    while True:
        if not worker.is_alive():
            raise SystemExit("Command worker stopped; service restart required")
        try:
            payload = telegram(
                token,
                "getUpdates",
                {
                    "offset": str(int(state.get("offset", 0))),
                    "timeout": str(OPTIONS["poll_timeout_seconds"]),
                    "allowed_updates": json.dumps(
                        ["message", "callback_query"] if checkout else ["message"]
                    ),
                    "limit": str(OPTIONS["poll_batch_size"]),
                },
            )
            failures = 0
            for update in payload.get("result", []):
                with state_lock:
                    state["offset"] = int(update["update_id"]) + 1
                    save_state(path, state)
                if query := update.get("callback_query"):
                    if checkout:
                        checkout.enqueue(query, work)
                    continue
                message = update.get("message") or {}
                if not authorized(message, admin_id):
                    continue
                text = str(message.get("text", ""))
                # Cheap local help and liveness remain responsive during long audits.
                name = text.split(maxsplit=1)[0].split("@", 1)[0].lower() if text else ""
                if name in {"/ping", "/help", "/start", "/metrics", "/monitor", "/alerts"}:
                    started = time.monotonic()
                    try:
                        reply = command(text, {})
                    except Exception:
                        reply = "Quick check failed. Use /status or the SSH CLI to investigate."
                    send_reply(token, admin_id, reply)
                    logging.info("Quick command completed in %.2fs", time.monotonic() - started)
                    continue
                if (
                    time.time() - float(message.get("date", time.time()))
                    > OPTIONS["command_max_age_seconds"]
                ):
                    send_reply(
                        token,
                        admin_id,
                        "This queued command has expired. Please send it again.",
                    )
                    continue
                try:
                    work.put_nowait(
                        (
                            message if message.get("photo") or message.get("document") else text,
                            float(message.get("date", time.time())),
                        )
                    )
                except queue.Full:
                    send_reply(
                        token,
                        admin_id,
                        "The command queue is full. Wait for results before retrying.",
                    )
        except Exception as error:
            failures += 1
            if failures == 1 or failures % 10 == 0:
                logging.warning("Telegram polling failed (%d): %s", failures, type(error).__name__)
            time.sleep(
                min(
                    OPTIONS["retry_max_delay_seconds"],
                    2 ** min(failures, OPTIONS["retry_max_exponent"]),
                )
            )


if __name__ == "__main__":
    main()
