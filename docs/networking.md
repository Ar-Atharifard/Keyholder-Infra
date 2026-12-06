# Subscription delivery and DNSTT

Test subscription downloads separately from proxy connectivity. Preserve existing
`/s/{token}` URLs and customer identities.

## Diagnose delivery

| Failure | Check |
|---|---|
| `ECONNREFUSED 127.0.0.1:10808` | Downloader's local proxy listener is running on that port |
| Direct timeout | DNS, IPv4/IPv6 routes, TLS/SNI/ECH; compare a working proxy |
| HTTP error / HTML | Gateway, browser challenges, upstream status and content type |
| Slow backend | Secret-safe request timings, Marzban latency, health and resource pressure |
| Import error after HTTP 200 | Base64/URI format and client/core transport support |

DNS resolution or a browser loading a decoy does not prove the downloader can
reach HTTPS. Browsers, downloaders and proxy cores have different ECH/TLS support.
Never bypass certificate checks, publish tokens in logs or use plaintext HTTP.

In v2rayNG 2.2.6, **Enable local proxy**, matching **Local proxy port** and disabling
**dynamic local proxy port** temporarily can diagnose a refused listener. Restart
the profile before retrying. The updater tries its local proxy then direct access;
a working VPN indicator alone does not prove the loopback listener exists.
[Versioned source](https://github.com/2dust/v2rayNG/blob/2.2.6/V2rayNG/app/src/main/java/com/v2ray/ang/handler/AngConfigManager.kt).

## Optional Cloudflare Worker

`../keyholder/integrations/cloudflare-subscription/worker.mjs` forwards only GET/HEAD `/s/{token}` to
one fixed HTTPS `UPSTREAM_ORIGIN`. It preserves content and usage metadata, rejects
redirects, strips credentials/cookies and disables caching. No DB or VPS service is
added. Existing links remain valid; alternate hostnames must be distributed separately.
This adds hostname diversity, not independent hosting or guaranteed filter resistance.

1. Run `node --test ../keyholder/integrations/cloudflare-subscription/worker.test.mjs`. CI additionally
   runs `runtime.test.mjs` with pinned workerd and a synthetic upstream. Locally set
   `WORKERD_BIN` to run that test. `cache: 'no-store'` conflicts with `cf.cacheTtl`.
2. Deploy via Wrangler using the private `deploy/cloudflare-subscription.wrangler.toml` config, or paste the module in the dashboard.
   Set `UPSTREAM_ORIGIN` to your canonical HTTPS origin only, without path/token.
3. Disable invocation logs/traces; dashboard pasting does not apply Wrangler settings.
   Keep the free plan; its account-wide request allowance is finite.
4. Test `/s/invalid` for 404, then a real authorized subscription privately. Check
   content, metadata, revoked-account behavior, direct and proxy modes on target ISPs.
   A browser success or synthetic 404 alone is insufficient.

Do not redirect canonical links or cache bearer responses. Rollback deletes only
the Worker. [Cloudflare limits](https://developers.cloudflare.com/workers/platform/limits/),
[logging](https://developers.cloudflare.com/workers/observability/logs/workers-logs/).

## Selective WARP egress

`scripts/warp_exit.py` renders a candidate from the shared Xray exit config and
a private WireGuard settings JSON file. Pass both paths in that order and direct
stdout to a protected candidate file. The settings include the device key, tunnel
addresses, peer and registration's three reserved bytes. The rendered config
contains both WARP and existing exit credentials.

The renderer uses the same Gemini and NotebookLM hostname families as the SOCKS
variant below. It runs after the existing deny rules and leaves the default
exit and shared DNS inbound on their current routes. Render from a baseline
config before adding either Google egress variant.

Test a real signed-out Gemini prompt and a signed-in NotebookLM session on an
isolated listener first. A reconnect can reuse the previous public IP.
Activate only in an approved window, with a permissions-preserving backup and
validation under the Xray service account. Restoring that backup and restarting
the exit rolls back the change. The existing recovery bundle captures the
installed exit config. [Xray WARP documentation](https://xtls.github.io/en/document/level-2/warp.html)

## Selective Google egress with a SOCKS upstream

`scripts/google_egress_route.py` renders a candidate config from stdin. Its
rules follow the existing deny rules and restrict the local SOCKS outbound to
the customer exit inbound and the Gemini/NotebookLM hostname families. The API
rule covers service-named hosts under Google's API namespaces, including the
Gemini web backend. URLs on a matched hostname use the same exit. A new hostname
outside those families needs a reviewed rule. Validate the candidate with the
installed Xray binary and service account before switching, and test real app
actions alongside unrelated traffic.

The optional `scripts/google_egress_failover.py` renderer takes private
WireGuard settings and creates an independent loopback helper. It uses WARP
for matching TCP traffic when the Xray HTTPS probe passes and uses the existing
Psiphon listener when WARP is unavailable. WARP DNS stays inside WireGuard.
Unknown destinations at the helper and UDP to matched destinations at the
shared exit are blocked. Other destinations stay on the shared exit's default
route. The probe checks Gemini reachability. If the web app rejects an otherwise
healthy exit, render the helper with `--force-psiphon` and verify a real prompt
before restoring automatic selection.

The optional transport and watchdog units use a private listener. The watchdog
retries confirmed transport failures three times, then pauses and exposes its
failure to the existing failed-unit monitor. A working HTTPS trace verifies
transport only. If Gemini returns a region error, run on the exit host:

```sh
sudo python3 /usr/local/libexec/keyholder/google_egress_check.py --reconnect
```

Then verify a real prompt. This restarts the upstream helper and can interrupt
sessions using it. For rollback, restore the pre-change exit config and restart
the shared Xray exit before disabling the helper and its watchdog.

## Personal DNSTT

DNSTT is an optional owner recovery tool, outside customer subscriptions,
Marzban accounting and production alerts. It needs a separate client helper:

```text
Xray client → loopback helper → recursive DNS → DNSTT → owner-only loopback Xray
```

The owner Xray uses independent credentials; customer credentials must not work
there. Bind both local TCP endpoints to loopback. Never put an unauthenticated
SOCKS server behind the public DNS tunnel. DNSTT uses Noise encryption; the inner
REALITY connection provides authentication and encrypted proxy transport.

Build pinned upstream `www.bamsoftware.com/git/dnstt.git@v1.20260501.0` with Go 1.26+,
apply `deploy/dnstt/dependency-updates.patch`, test and scan dependencies, and record
binary hashes. The sample units are in `deploy/systemd/`. Set the DNSTT upstream
to the independent owner listener, not a Marzban inbound. DNS-only A/AAAA and NS
records expose the authoritative address; normal Cloudflare proxying cannot hide it.
Review any UDP 53 allowance using the firewall procedure in [Operations](operations.md).

Store root-owned 0600 owner export metadata using
`deploy/dnstt-client.example.json` at `/etc/keyholder/dnstt-personal-client.json`:

```sh
keyholder personal dnstt --save-link ./owner-dnstt.json
dnstt-client -doh https://RESOLVER/dns-query -pubkey-file server.pub t.example.com 127.0.0.1:7000
```

Import the exported `profile_uri`; run the helper separately. This is not one-click
customer delivery. Standard Xray clients cannot start DNSTT from a subscription URI.
Keep keys, owner config and binaries in encrypted recovery backups; personal service
activation after recovery is opt-in. Test browsing, not only idle delay. Throughput
and availability depend on the resolver. [DNSTT protocol](https://www.bamsoftware.com/software/dnstt/protocol.html).

## Personal MASQUE recovery

Install a Linux release from [Aether](https://github.com/CluvexStudio/Aether/releases)
and verify its archive against the release checksum. Run
`keyholder personal masque --binary /absolute/path/to/aether`. The private operator
configuration can set `aether_binary` and `masque_state` to avoid repeating paths.

This starts HTTP/2 with fragmentation on SOCKS `127.0.0.1:1819`; it does not change
system proxy settings. Point your administrator client at that local SOCKS proxy.
Ctrl+C stops it. `--scan balanced` chooses verified endpoints; `--fresh` ignores a
saved endpoint. Try `--scan ironclad` for end-to-end scanning, `--no-fragment` for
ordinary HTTP/2 TLS, or `--ipv6` when appropriate. Register keys separately through
an already working local proxy, then start the tunnel directly:

```sh
keyholder personal masque --register --register-proxy socks5://127.0.0.1:10808
keyholder personal masque --fresh --scan balanced
```

The registration proxy is used only by the first command. Identity keys stay
in the private state directory. First registration and subsequent startup checks
need Cloudflare's WARP API; a filtered API can cause long retries or failure.
It uses Cloudflare's exit, independently of your VPS, Marzban quotas and routing.
