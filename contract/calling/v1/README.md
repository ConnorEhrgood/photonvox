# contract/calling/v1: device ↔ vox-gateway

**Status:** a stub (P0, 2026-12-11). P1 fills it. The spec is [docs/A1-PLAN.md §6.1–6.3](../../../docs/A1-PLAN.md#6-contract-contractcallingv1).

The messages a PhotonVox app device and vox-gateway exchange over `wss://<gateway host>/v1/device`, subprotocol `photonvox.calling.v1`:
JSON envelopes `{id, type, ts, body}`, acks, close codes and the device's signing strings. No message ever carries a SIP credential.

What P1 adds here:

| File | What |
|---|---|
| `calling.schema.json` | JSON Schema 2020-12: one `$def` per message, a top-level `oneOf` on `type`, `additionalProperties: false` everywhere |
| `samples/<type>.<n>.json` | Valid messages |
| `invalid/*.json` | Messages each suite must refuse, with the field named |
| `vectors.json` | The connect, enroll and pair signing strings, with signatures from a TEST-ONLY key and negative cases |

It is validated from three languages: Python (`api/tests/unit/test_calling_contract.py`), Go (`gateway/internal/protocol/contract_test.go`)
and TypeScript (`packages/calling/test/contract.test.ts`).
