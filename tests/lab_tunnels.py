"""Authenticated two-VM traffic checks using deployment generators/templates."""

import base64
import grp
import hashlib
import http.server
import io
import json
import os
import secrets
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path("/var/lib/keyholder-lab-tunnels")
IMAGE = "gozargah/marzban@sha256:953700b0b91b35dcd5165072fc7029fc3c5bd6ed10d644f80d7cb9a84a9a27f1"
GROUP = "keyholder-lab-tunnel"
PATHS = {"forward": 19987, "frp": 19984, "rathole": 19986}


def run(*args):
    return subprocess.run(args, capture_output=True, check=True, timeout=60).stdout


def artifacts(target: Path):
    """Cache verified archives and extract only the named regular-file payloads."""
    lock = Path(__file__).parents[1] / "deploy/fixtures/tunnel-artifacts.json"
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    hashes = {}
    for entry in json.loads(lock.read_text()):
        archive = target / entry["archive"]
        if archive.exists():
            with archive.open("rb") as cached:
                data = cached.read(32 * 1024 * 1024 + 1)
        else:
            with urllib.request.urlopen(entry["url"], timeout=30) as response:
                data = response.read(32 * 1024 * 1024 + 1)
        if len(data) > 32 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("Lab artifact checksum mismatch: " + entry["archive"])
        if not archive.exists():
            with tempfile.NamedTemporaryFile(dir=target, delete=False) as temporary:
                try:
                    temporary.write(data)
                    temporary.close()
                    os.replace(temporary.name, archive)
                finally:
                    Path(temporary.name).unlink(missing_ok=True)
        for binary, member in entry["members"].items():
            if entry["archive"].endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as package:
                    payload = package.read(member)
            else:
                with tarfile.open(fileobj=io.BytesIO(data)) as package:
                    info = package.getmember(member)
                    if not info.isfile():
                        raise ValueError("Lab artifact payload must be a regular file")
                    payload = package.extractfile(info).read()
            destination = target / binary
            destination.write_bytes(payload)
            destination.chmod(0o755)
            hashes[binary] = hashlib.sha256(payload).hexdigest()
    print(json.dumps(hashes))


def write_private(name, content):
    path = ROOT / name
    path.write_text(content)
    os.chown(path, 0, grp.getgrnam(GROUP).gr_gid)
    path.chmod(0o640)


def self_signed(stem, common_name):
    run(
        "openssl",
        *"req -x509 -newkey rsa:2048 -nodes -days 1".split(),
        "-subj",
        "/CN=" + common_name,
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "subjectAltName=DNS:" + common_name,
        "-keyout",
        str(ROOT / (stem + ".key")),
        "-out",
        str(ROOT / (stem + ".crt")),
    )


def reverse_configs(domestic):
    noise = [
        line.strip()
        for line in run(str(ROOT / "rathole"), "--genkey").decode().splitlines()
        if line.strip()
    ]
    private, public = (noise[noise.index(label) + 1] for label in ("Private Key:", "Public Key:"))
    if any(len(base64.b64decode(key, validate=True)) != 32 for key in (private, public)):
        raise ValueError("Invalid synthetic Noise identity")
    # A dedicated lab CA signs distinct server and client certificates for mTLS.
    self_signed("frp-ca", "keyholder-lab-ca")
    for side, usage in (("server", "serverAuth"), ("client", "clientAuth")):
        stem = str(ROOT / ("frp-" + side))
        run(
            "openssl",
            *"req -new -newkey rsa:2048 -nodes -subj /CN=localhost".split(),
            "-keyout",
            stem + ".key",
            "-out",
            stem + ".csr",
        )
        extension = ROOT / "certificate.ext"
        extension.write_text(
            "basicConstraints=critical,CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=" + usage + "\nsubjectAltName=DNS:localhost\n"
        )
        run(
            "openssl",
            "x509",
            "-req",
            "-in",
            stem + ".csr",
            "-CA",
            str(ROOT / "frp-ca.crt"),
            "-CAkey",
            str(ROOT / "frp-ca.key"),
            *"-CAcreateserial -days 1 -extfile".split(),
            str(extension),
            "-out",
            stem + ".crt",
        )
        for suffix in ("key", "crt"):
            path = ROOT / ("frp-" + side + "." + suffix)
            write_private(path.name, path.read_text())
    write_private("frp-ca.crt", (ROOT / "frp-ca.crt").read_text())
    for tunnel in ("frp", "rathole"):
        token = secrets.token_urlsafe(32)
        for side in ("server", "client"):
            text = (ROOT / f"{tunnel}-{side}.template").read_text()
            for old, new in {
                "DOMESTIC_IPV4": domestic,
                "REPLACE_TOKEN": token,
                "REPLACE_PRIVATE_KEY": private,
                "REPLACE_PUBLIC_KEY": public,
                "BACKHAUL_SNI": "localhost",
            }.items():
                text = text.replace(old, new)
            if tunnel == "frp":
                text = text.replace("/etc/keyholder-frp/", str(ROOT) + "/frp-")
                if side == "server":
                    text = text.replace(
                        'bindAddr = "127.0.0.1"', "bindAddr = " + json.dumps(domestic)
                    )
                else:
                    text = text.replace("serverPort = 443", "serverPort = 24431")
            write_private(f"{tunnel}-{side}.toml", text)


def prepare(address: str, source: str):
    from forward_config import configurations

    for port in (19981, 24432, 29443):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                listener.bind(("0.0.0.0", port))
            except OSError:
                raise ValueError(f"Lab fixture port {port} is already in use") from None
    container = (
        run("docker", "create", "--pull", "never", "--network", "none", IMAGE).decode().strip()
    )
    try:
        run("docker", "cp", container + ":/usr/local/bin/xray", str(ROOT / "xray"))
    finally:
        run("docker", "rm", container)
    (ROOT / "xray").chmod(0o755)
    output = run(str(ROOT / "xray"), "x25519").decode()
    keys = {
        line.split(":", 1)[0].strip().lower(): line.split(":", 1)[1].strip()
        for line in output.splitlines()
        if ":" in line
    }
    account = {"user": "lab", "pass": secrets.token_urlsafe(32)}
    settings = ROOT / "components.json"
    settings.write_text(
        json.dumps({"forward": {"server_listen": address, "reality_target_port": 29443}})
    )
    settings.chmod(0o600)
    os.environ["KEYHOLDER_COMPONENT_CONFIG"] = str(settings)
    server, client = configurations(
        address,
        "localhost",
        str(uuid.uuid4()),
        keys["private key"],
        keys["public key"],
        secrets.token_hex(4),
        account,
        source,
    )
    exit_config = {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {
                "listen": "127.0.0.1",
                "port": 19981,
                "protocol": "socks",
                "settings": {"auth": "password", "accounts": [account], "udp": True},
            }
        ],
        "outbounds": [{"protocol": "freedom"}],
    }
    for name, value in [
        ("server", server),
        ("client", client),
        ("exit", exit_config),
        ("account", account),
    ]:
        path = ROOT / (name + ".json")
        path.write_text(json.dumps(value))
        os.chown(path, 0, grp.getgrnam(GROUP).gr_gid)
        path.chmod(0o640)
    self_signed("server", "localhost")
    for name in ("server.key", "server.crt"):
        os.chown(ROOT / name, 0, grp.getgrnam(GROUP).gr_gid)
        (ROOT / name).chmod(0o640)
    reverse_configs(source)


def serve():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = ("keyholder-lab:" + self.path + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 29443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.set_ecdh_curve("X25519")
    context.set_alpn_protocols(["h2", "http/1.1"])
    context.load_cert_chain(ROOT / "server.crt", ROOT / "server.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


def check():
    account = json.loads((ROOT / "account.json").read_text())
    path = "/canary/" + secrets.token_hex(8)

    def request(port, password):
        command = [
            "curl",
            "-q",
            "--config",
            "-",
            "--noproxy",
            "",
            "--proxy",
            f"socks5h://127.0.0.1:{port}",
            "--cacert",
            str(ROOT / "server.crt"),
            "--http1.1",
            "--connect-timeout",
            "3",
            "--max-time",
            "8",
            "--max-filesize",
            "4096",
            "--silent",
            "--fail",
            "https://localhost:29443" + path,
        ]
        return subprocess.run(
            command,
            input="proxy-user = " + json.dumps("lab:" + password) + "\n",
            text=True,
            capture_output=True,
            timeout=10,
        )

    # The destination exists only on the foreign loopback, so a local bypass
    # cannot satisfy this check. Certificate verification remains enabled.
    for name, port in PATHS.items():
        for _ in range(10):
            result = request(port, account["pass"])
            if result.returncode == 0 and result.stdout == "keyholder-lab:" + path + "\n":
                break
            time.sleep(1)
        else:
            raise ValueError("Authenticated HTTPS failed through " + name)
        for _ in range(3):
            result = request(port, account["pass"])
            if result.returncode or result.stdout != "keyholder-lab:" + path + "\n":
                raise ValueError("Repeated authenticated traffic failed through " + name)
            time.sleep(1)
        if request(port, "incorrect-password").returncode == 0:
            raise ValueError("Incorrect SOCKS credentials accepted through " + name)
    print(
        json.dumps(
            {
                "passed": True,
                "paths": list(PATHS),
                "checks": [
                    "authenticated_https",
                    "verified_tls",
                    "repeated_traffic",
                    "wrong_password_refused",
                ],
            }
        )
    )


def health(side):
    names = (
        ["client", "frps", "rathole-server"]
        if side == "domestic"
        else ["tls", "exit", "server", "frpc", "rathole-client"]
    )
    for name in names:
        result = run(
            "systemctl",
            "show",
            "keyholder-lab-tunnel-" + name,
            "--property=ActiveState,SubState,NRestarts",
        ).decode()
        values = dict(line.split("=", 1) for line in result.splitlines())
        if values != {"ActiveState": "active", "SubState": "running", "NRestarts": "0"}:
            raise ValueError("Lab service failed sustained health check: " + name)


def validate(side):
    import tomllib

    for config in ["client"] if side == "domestic" else ["exit", "server"]:
        run(str(ROOT / "xray"), "run", "-test", "-config", str(ROOT / (config + ".json")))
    frp = "server" if side == "domestic" else "client"
    run(
        str(ROOT / ("frps" if side == "domestic" else "frpc")),
        "verify",
        "-c",
        str(ROOT / ("frp-" + frp + ".toml")),
    )
    # Rathole has no check-only flag; parse as its service user, then require
    # the actual process and traffic to remain healthy after startup.
    with (ROOT / ("rathole-" + frp + ".toml")).open("rb") as source:
        tomllib.load(source)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        action = sys.argv[1]
        if action == "artifacts":
            artifacts(Path(sys.argv[2]))
            raise SystemExit(0)
        if Path(__file__).resolve().parent != ROOT:
            raise ValueError("Use only the installed disposable lab fixture")
        if action == "prepare":
            prepare(*sys.argv[2:])
        elif action == "serve":
            serve()
        elif action == "check":
            check()
        elif action == "health":
            health(sys.argv[2])
        elif action == "validate":
            validate(sys.argv[2])
        else:
            raise ValueError("Unknown lab operation")
    except Exception as error:
        print(
            json.dumps(
                {
                    "passed": False,
                    "error": type(error).__name__,
                    "detail": str(error)
                    if isinstance(error, ValueError)
                    else "Lab forward operation failed; raw diagnostics withheld",
                }
            )
        )
        raise SystemExit(1) from None
