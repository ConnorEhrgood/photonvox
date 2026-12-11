# contract/gateway/v1: vox-api → vox-gateway

**Status:** a stub (P0, 2026-12-11). P1 fills it. The spec is [docs/A1-PLAN.md §6.4](../../../docs/A1-PLAN.md#64-contractgatewayv1-vox-api--vox-gateway-admin-api).

The gateway's admin API: vox-api pushes each phone system's registry (its lines and devices) to the instance's gateway as one sealed
snapshot. Requests are HMAC-signed in vox-agent's exact form (`X-PhotonVox-Signature`); the snapshot body is AES-256-GCM sealed with a key
derived from the gateway secret by HKDF.

What P1 adds here:

| File | What |
|---|---|
| `registry.schema.json` | The plaintext snapshot (`photonvox-registry.v1`) |
| `envelope.schema.json` | The `PUT /v1/registry/{domain}` body: `{instance_id, revision, sealed}` |
| `status.schema.json` | The `GET /v1/status` answer |
| `samples/`, `invalid/` | Valid and refused documents |
| `vectors.json` | HKDF → AES-GCM sealing with a fixed nonce, an `X-PhotonVox-Signature` header and a TURN REST credential |

It is validated from Python (`api/tests/unit/test_gateway_contract.py`) and Go (`gateway/internal/protocol/contract_test.go`).
