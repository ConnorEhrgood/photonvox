# gateway: vox-gateway

A Go service on each engine. The softphones connect to it over a WebSocket with a device key; it registers their lines with FreeSWITCH on localhost and carries the call's signaling. Sound goes straight
between the device and FreeSWITCH, or through coturn. No device ever gets a SIP password.

| Path | What |
|---|---|
| `cmd/vox-gateway/` | The service. `vox-gateway -check` checks its settings without serving |
| `cmd/vox-gateway-testbed/` | The gateway with a fake FreeSWITCH, for `packages/calling`'s tests |
| `internal/session`, `internal/calls`, `internal/sipua` | A device's session, its calls, SIP to FreeSWITCH |
| `internal/devauth`, `internal/registry`, `internal/admin` | Device sign-in, the sealed registry vox-api pushes, the admin API |
| `internal/presence`, `internal/push`, `internal/turn`, `internal/limits` | Colleagues' states, waking a phone, relay credentials, limits |
| `internal/fakefs`, `internal/fakedevice` | Test doubles |
| `install.sh`, `vox-gateway.service` | Installing and updating it on an engine |
| `scripts/` | `build.sh` (reproducible), `cover-gate.sh` |

```bash
make test-gateway          # from the repository's root: vet, race tests, the coverage gate. Go 1.27.5 only
gateway/scripts/build.sh   # prints the binary's SHA-256; the same commit gives the same bytes
```

**Interfaces.** Devices on 8443: [contract/calling/v1](../contract/calling/v1/README.md). vox-api on 8782, signed, on the management network only: [contract/gateway/v1](../contract/gateway/v1/README.md).
Settings, credentials, the update that waits for calls to end, and rolling back: [OPERATIONS.md](../docs/OPERATIONS.md) §3 and §9.

**An emergency call never waits,** is never refused by a limit, and survives a sign-out and a drain. Tests hold each of these; keep them.
