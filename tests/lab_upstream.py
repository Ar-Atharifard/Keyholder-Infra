"""Synthetic subscription provider, reachable only on the internal lab network."""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

LINK = (
    "vless://12345678-1234-4234-9234-123456789abc@192.0.2.1:9443"
    "?type=xhttp&security=reality&sni=direct.example&host=direct.example"
    "&path=%2Fx&pbk=" + "A" * 43 + "&sid=01234567#Lab"
)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path != "/lab_account" or self.headers.get("Authorization") != (
            "Bearer " + os.environ["KEYHOLDER_ADMIN_KEY"]
        ):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header(
            "Subscription-Userinfo", "upload=123; download=456; total=1073741824; expire=1893456000"
        )
        self.end_headers()
        self.wfile.write(LINK.encode())


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
