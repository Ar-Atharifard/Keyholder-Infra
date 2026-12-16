# Gemini through Psiphon on a VPN exit

This guide assumes a working Xray VPN and a Linux exit VPS with systemd. In a
two-server setup, keep the existing backhaul and run Psiphon on the exit VPS.
VPN clients keep their existing profiles.

```text
VPN client → entry/backhaul → shared Xray exit → hostname helper → primary Psiphon
                                     └─ YouTube and ordinary traffic → direct exit
```

## Start two exits

Install Aether and a compatible `psiphon-tunnel-core` binary on the exit VPS.
With both binaries under `/usr/local/bin`, save this template as
`/etc/systemd/system/psiphon-egress@.service`.

```ini
[Unit]
Wants=network-online.target
After=network-online.target

[Service]
DynamicUser=yes
StateDirectory=psiphon-%i
StateDirectoryMode=0700
WorkingDirectory=/var/lib/psiphon-%i
ExecStart=/usr/local/bin/aether --psiphon-only --bind 127.0.0.1:%i --psiphon-region US --psiphon-mode auto --psiphon-bin /usr/local/bin/psiphon-tunnel-core --psiphon-dir state --startup-secs 25
Restart=on-failure
RestartSec=20s
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes

[Install]
WantedBy=multi-user.target
```

Start the two instances and repeat the connectivity check with each port.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now psiphon-egress@29930.service psiphon-egress@29931.service

curl -q --noproxy '' --proxy socks5h://127.0.0.1:29930 \
  --max-time 10 -sS -o /dev/null -w '%{http_code}\n' \
  https://www.google.com/generate_204
```

HTTP 204 checks Google HTTPS. To qualify an exit, verify its public US
egress and send a simple signed-out Gemini prompt in a browser using that
SOCKS proxy with remote DNS. Require a real reply containing a fresh phrase
from the prompt. Verify that the standby uses a different public address
and that its address stays stable across the prompt check.

## Route selected hostnames

1. On a separate VPN entry host, route the selected hostnames over each
   profile's existing backhaul before any catch-all local geo-IP rule. Keep
   private-destination guards ahead of the hostname rules.
2. On the exit VPS, route selected Google TCP traffic to an Xray SOCKS
   helper on `127.0.0.1:29943`. Start with `domain:gemini.google.com`,
   `domain:gemini.google` and `domain:gemini.gstatic.com`. For AI Studio
   and Google APIs, add `domain:aistudio.google.com` and
   `domain:googleapis.com`. The latter covers
   `generativelanguage.googleapis.com/v1beta/interactions` by hostname.
   Put YouTube exceptions ahead of broad Google rules, including
   `geosite:youtube`, `domain:googlevideo.com`, `domain:ytimg.com`,
   `domain:youtubei.googleapis.com` and `domain:youtube.googleapis.com`.
   Keep unrelated traffic on the ordinary exit.
3. Give the helper a loopback SOCKS inbound, a SOCKS outbound pointing at
   the chosen Psiphon port, and a `blackhole` outbound. Route the same
   allowlist to Psiphon and everything else to `blackhole`. Preserve
   destination names through the backhaul and SOCKS hops. TLS stays
   end to end. Bind the helper and both Psiphon listeners to loopback.
4. Set the helper's systemd `Wants` and `After` to the chosen instance.
   Validate the Xray config with the service's own binary and user.
   Verify a real prompt through an authenticated VPN profile, then verify
   ordinary traffic still takes its usual path.

For an API check, send an authenticated request from the machine that runs
the application. An HTTP 403 can arrive through the intended exit. Read
Google's error details before attributing it to region. With hostname-based
routing, an IP-only connection needs a visible TLS hostname for Xray
sniffing to classify it as Google traffic.

## Monitor and switch

Check transport and the customer-path prompt separately about every five
minutes. Retry a delivery failure once. Treat a probe error or an
unrecognized reply format as inconclusive. Keep the verdict and timestamp
and alert when checks become stale. Test signed-in web and mobile clients
separately if they matter to your setup.

If the primary fails, qualify the standby again. Back up the helper config
and unit with their permissions. Change the SOCKS port and systemd dependency
together, reload systemd, and restart only the helper. Existing Google streams
may drop. If an authenticated customer-path prompt fails, restore both files,
reload systemd and restart the helper again.

Repair only the spare. Try at most two reconnects per 30-minute window and
stop when a candidate qualifies. A reconnect can reuse the same address.
If both exits fail, recovery depends on Psiphon supplying an exit Gemini
accepts. Start with manual switching. Automation needs a prompt check that
runs through your own VPN profile, plus a tested rollback.
