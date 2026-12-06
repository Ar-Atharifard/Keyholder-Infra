"""Recover the Google egress transport without restarting the shared Xray exit."""

import argparse
import fcntl
import ipaddress
import subprocess
import time
from pathlib import Path


SERVICE = "keyholder-google-egress.service"
STATE = Path("/var/lib/keyholder-google-egress-check")
TRACE = "https://www.cloudflare.com/cdn-cgi/trace"


def probe():
    result = subprocess.run(
        ["curl", "-fsS", "--noproxy", "", "--proxy", "socks5h://127.0.0.1:29921",
         "--max-time", "5", TRACE],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            if line.startswith("ip="):
                try:
                    return str(ipaddress.ip_address(line[3:]))
                except ValueError:
                    return None
    return None


def restart():
    try:
        result = subprocess.run(
            ["systemctl", "restart", SERVICE], check=False, timeout=35,
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def wait_for_exit():
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        if address := probe():
            return address
        time.sleep(4)
    return None


def recover(state, manual=False):
    paused = state / "paused"
    exit_ip = state / "exit-ip"

    def healthy(address):
        if not exit_ip.exists() or exit_ip.read_text() != address:
            exit_ip.write_text(address)
        paused.unlink(missing_ok=True)
        return True

    if manual:
        previous = probe()
        if previous is None and exit_ip.exists():
            previous = exit_ip.read_text()
        if restart() and (address := wait_for_exit()):
            difference = "changed" if previous and address != previous else "unchanged or unknown"
            print(f"Transport ready. Exit IP {difference}. Verify with a real Gemini prompt.")
            return healthy(address)
        paused.touch()
        print("Manual reconnect did not restore transport.")
        return False

    for check in range(3):
        if address := probe():
            return healthy(address)
        if paused.exists():
            return False
        if check < 2:
            time.sleep(5)

    # Persist the pause before restarting, so a killed check cannot start a retry loop.
    paused.touch()
    for delay in (5, 15, 30):
        time.sleep(delay)
        if restart() and (address := wait_for_exit()):
            print("Google egress transport recovered.")
            return healthy(address)
    print("Google egress transport remains unavailable after three restarts.")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reconnect", action="store_true")
    args = parser.parse_args()
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args.reconnect:
                parser.exit(1, "An egress check or reconnect is already running.\n")
            return
        if not recover(STATE, args.reconnect):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
