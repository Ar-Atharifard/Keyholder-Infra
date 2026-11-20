# SOCKS response writer fix

This patch serializes each SOCKS TCP connection's response writes using Xray's
existing `mux.MutexWriter`. It changes one import and one writer expression in
`proxy/socks/server.go`. It does not enable multiplexing or change VLESS, UDP,
routing, encryption, buffering or the shared `BufferToBytesWriter` implementation.

`BufferToBytesWriter` reuses a slice of byte slices. Concurrent calls can corrupt
that cache and stall its write loop. The wrapper locks the complete
`WriteMultiBuffer` call, including cleanup, and returns the original error. Each
connection gets its own mutex. The previous patch's disabled `BufferedWriter`
also locked correctly, but acquired an unused 8 KiB pooled buffer.

## Build

Use clean upstream source. Do not apply this over the previous patch.
The commands below pin the version validated here; review future upstream changes
before carrying the patch forward. Build on the workstation, not a busy VPS.

From this directory, obtain the official source and apply the patch:

```sh
curl --fail --location https://github.com/XTLS/Xray-core/archive/refs/tags/v26.11.9.tar.gz -o xray-source.tar.gz
printf '%s  %s\n' d5a47bed1b85e1cdfe3cb2f88a02e2db7144f0f8bee541d20b84fafa8fdf6c8d xray-source.tar.gz | sha256sum --check
tar -xzf xray-source.tar.gz
cd Xray-core-26.11.9
git apply --check ../socks-writer-lock.patch
git apply ../socks-writer-lock.patch
cp ../socks_writer_test.go proxy/socks/
GOTOOLCHAIN=go1.27.3 go test -race ./proxy/socks ./common/mux ./common/buf -timeout=45s
GOTOOLCHAIN=go1.27.3 go test -race ./proxy/socks -run TestSOCKSConcurrentResponseWrites -count=20 -timeout=20s
CGO_ENABLED=0 GOTOOLCHAIN=go1.27.3 go build -trimpath -buildvcs=false -gcflags='all=-l=4' -ldflags='-X github.com/xtls/xray-core/core.build=676eaf6-kh-sockslock2 -s -w -buildid=' -o xray-kh-sockslock2 ./main
sha256sum xray-kh-sockslock2
./xray-kh-sockslock2 version
```

Dependencies are checked against upstream `go.sum`; Go selects the pinned compiler.
`*_test.go` files are excluded from the production executable. On clean unpatched
source, the regression test reports races and can stall; keep its timeout.

## Deployment

A patch is a source diff, not a runtime plugin. Compile it into a separate Xray
binary. Keep the previous executable and record the new binary/source/patch hashes.
Transfer the binary, verify its hash on the server, and run `xray run -test` against
the real exit configuration with the existing `XRAY_LOCATION_ASSET` directory.
First test a candidate on temporary loopback ports without touching customer ports.

Switch only the exit service's `ExecStart` to the versioned executable, reload
systemd, and restart that service. Update the configured executable in
`/etc/keyholder/xray-restart.json` as part of the same change. Verify `/proc/PID/exe`,
listener readiness, authenticated traffic and repeated tunnel canaries. On failure,
restore both service/restart configurations and restart the previous executable.
Keep the old binary until acceptance. Capture the new artifacts in the off-server
backup; a successful upload is not a restore rehearsal.

The current Braavos service and exact rollback files are recorded in the private
validation guide. Standard panel/node cores can keep their official binaries.
