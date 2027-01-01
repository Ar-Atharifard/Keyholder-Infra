"""Measure subscription reachability from the entry network without customer credentials."""

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def reachable(target):
    host, destination = target
    result = subprocess.run(
        [
            "curl",
            "-q",
            "-s",
            "--noproxy",
            "*",
            "--connect-to",
            f"{host}:443:{destination}:443",
            "-m",
            "8",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            "-A",
            "v2rayN",
            f"https://{host}/s/" + "0" * 43,
        ],
        capture_output=True,
        timeout=10,
    )
    return result.returncode == 0 and result.stdout == b"404"


if __name__ == "__main__":
    _, host, edge, direct = sys.argv
    with ThreadPoolExecutor(3) as pool:
        paths = list(pool.map(reachable, [(host, dst) for dst in (edge, "127.0.0.1", direct)]))
    target = Path("/var/lib/keyholder-monitor/paths.json")
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": time.time(), "paths": paths}))
    tmp.replace(target)
