# scripts

Run from the repository's root. "Test host" is the shared Docker host of [DEV.md](../docs/DEV.md#lxc-800-is-shared); its rules are there.

| Script | What |
|---|---|
| `test-all.sh [--no-api] [--smoke]` | Every suite, in order. The gate before a merge |
| `remote-test.sh [pytest args]` | The API's full suite on the test host |
| `smoke-stack.sh` | Builds and boots the whole stack on the test host and checks it from outside |
| `deploy.sh` | **Production.** Ships the current commit to the Photon host ([DEPLOY.md](../docs/DEPLOY.md)) |
| `rehearse-deploy.sh` | A first deploy rehearsed on the test host |
| `dev-stack.sh` | The development stack on the test host, and its seeds |
| `demo-sim.sh`, `demo-dashboard.sh` | The demo's simulator, and its dashboard's figures |
| `sipp.sh` | Test calls on the test host ([sipp/](../sipp/README.md)) |
| `staging-check.sh` | Reads the staging engine: it reaches no carrier and opens nothing |
| `inventory/` | Read-only reports on an engine ([README](inventory/README.md)) |
| `relock.sh` | Rebuilds the API's package lock files |
| `register-android-client.py` | Registers the Android app in PhotonID; says what it would do unless told to |
| `gdms-reference.mjs`, `tts-samples.py` | Pulls Grandstream's API reference; makes voice samples |
| `tests/` | Tests of `deploy.sh` and of the test host's guards, against fakes |
