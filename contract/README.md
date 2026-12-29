# contract: what the parts agreed to say to each other

Schemas, samples and vectors that the tests on both sides read. **Change the contract first, then the code on both sides.** A changed meaning is a new version, not an edit.

| Contract | Between | Kept by | Checked by |
|---|---|---|---|
| [calling/v1](calling/v1/README.md) | The softphones and vox-gateway, and what a device tells vox-api | this repository | `api/tests/unit/test_calling_contract.py`, `gateway/internal/protocol`, `packages/calling/test` |
| [gateway/v1](gateway/v1/README.md) | vox-api and vox-gateway's admin API | this repository | `api/tests/unit/test_gateway_contract.py`, `gateway/internal` |
| [console-feed](console-feed/README.md) | PhotonVox and PhotonConsole, which does not read it yet | this repository | `api/tests/unit/test_console_feed_contract.py`, `api/tests/api/test_console_feed_api.py` |
| `phone-system/` | The phone system's document: its JSON Schema and samples | `api/app/document/model.py` | `api/tests/unit/test_contract.py` |
| `people/headings.json` | The column headings the import of people understands, in the web app and the API | this repository | `api/tests/unit/test_import_templates.py`, `web/src/lib/people.test.ts` |
| [phone-buttons](phone-buttons/README.md) | The API and the web app: the phone models' keys | `api/app/buttons/shapes.py` | `api/tests/unit/test_buttons.py` |
| [transfers](transfers/README.md) | The API and the web app: number transfers | `api/app/routes/transfers.py` | `api/tests/api/test_transfers_contract.py` |
| [gdms](gdms/README.md) | PhotonVox and Grandstream's GDMS | Grandstream; samples only | `api/tests/unit/test_gdms_contract.py` |
| [yealink](yealink/README.md) | PhotonVox and Yealink's redirect service | Yealink; samples only | `api/tests/unit/test_yealink_rps.py` |

`make_vectors.py` writes the signature vectors of the first two: `~/.venvs/photonvox/bin/python contract/make_vectors.py`, from the repository's root. Its keys are public test keys.
