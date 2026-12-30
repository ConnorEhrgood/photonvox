# PhotonVox

Photon's phone system: a web app with which integrators and customers run a business phone system without ever seeing the engine. It compiles a described phone system into rows on Photon's
FusionPBX/FreeSWITCH engines, sets up Grandstream desk phones from a barcode scan, watches everything in one pane, and has its own softphone (browser and Android). People sign in with
PhotonID; organizations and sites come from its directory.

**Real customers and real 911 calls run on it.** Read [the security must-haves](docs/DEV.md#security-must-haves) before changing anything that touches calls.

## State

| | |
|---|---|
| Built, on `main` | Phone systems (users, numbers, menus, groups, hours, paging, call handling), publish and drift check, two carriers (HTC, Telnyx), 911 per site, enrollment by barcode, monitoring and alerts, the PhotonConsole feed, the browser and Android softphones. Part by part: [ARCHITECTURE.md](docs/ARCHITECTURE.md#built-and-not-built) |
| Built, switched off | See [Feature flags](#feature-flags) |
| Live | The cloud: commit 48eb4c0, schema 0035, since 2026-12-28 04:09 UTC, per the deploy record; not read on the host. More: [DEPLOY.md](docs/DEPLOY.md#what-is-live). The engine: [LIVE-A.md](docs/LIVE-A.md), from records too |
| Not built | iOS, macOS and Windows apps, 911 from devices without cellular, the daily spend limit, partner trunks, the standby engine |

## Layout

| Folder | What | Where it runs |
|---|---|---|
| [api/](api/README.md) | The API, the worker and the monitor (Python, FastAPI, PostgreSQL), and the operator's command line `app.manage` | The Photon host |
| [web/](web/README.md) | The web app, with the browser softphone (React, TypeScript, Vite) | The Photon host |
| [gateway/](gateway/README.md) | vox-gateway: between the softphones and FreeSWITCH (Go) | On each engine |
| [agent/](agent/README.md) | vox-agent: the few signed operations PhotonVox may ask of an engine (Python, one file) | On each engine |
| [packages/calling/](packages/calling/README.md) | `@photonvox/calling`: the calling engine both softphones share (TypeScript) | In the web and Android apps |
| [apps/mobile/](apps/mobile/README.md) | The Android app (React Native, Kotlin) | Phones |
| [engine/](engine/README.md) | Scripts and proofs for the FusionPBX engines | On an engine, or on the test host |
| [contract/](contract/README.md) | What the parts, and other products, agreed to say to each other | Read by the tests |
| [sim/](sim/README.md) | The demo organization's simulated phones and calls | The test host |
| [sipp/](sipp/README.md) | SIPp image and call scenarios for the engine tests | The test host |
| [scripts/](scripts/README.md) | Test, deploy and development scripts | The developer's machine |
| [deploy/](deploy/README.md) | The proxy's site file | The Photon host |
| [docs/](#the-documents) | The documents, below | |
| `spikes/`, `engine/spike/` | Prototypes that answered the questions in [SPIKES.md](docs/SPIKES.md). Not product code | Nowhere |

## From a fresh clone

You need Python 3.11 or newer, Node 22 or newer, Go 1.27.5 at `~/.local/go1.27.5`, and the `photon-ui` repository beside this one (the shared shell is checked against it).

```bash
python3 -m venv ~/.venvs/photonvox && ~/.venvs/photonvox/bin/pip install -r api/requirements-dev.txt
(cd web && npm ci)

make test-unit        # the API's logic, no database
make test-web         # types and Vitest
scripts/test-all.sh --no-api     # everything that needs no other host
```

The Makefile's targets are `test`, `test-unit`, `test-web`, `test-api`, `test-gateway`, `test-calling`, `test-mobile`, `smoke` and `screenshots`. The API's full suite needs
PostgreSQL and Docker and runs on a test host (`make test-api`). **No CI runs on a push:** `scripts/test-all.sh` is the gate before a merge; `.github/workflows/softphone.yml` starts by hand only.
Running the app locally, ports and the test host's rules: [DEV.md](docs/DEV.md).

## Deploy and roll back

`scripts/deploy.sh` from a clean checkout ships that commit to the Photon host. It ends in `deployed <sha>` or it is not deployed. To go back, start the images that ran before, without
migrations. Both, with what to look at before and after: [DEPLOY.md](docs/DEPLOY.md#deploy-a-new-version). A deploy needs the owner's approval, and so does every command on a live engine.

## Feature flags

Settings in the host's `.env`; the code's defaults are in `api/app/config.py`, the explanations in `.env.example`.

| Setting | Default | What it switches |
|---|---|---|
| `NUMBER_TRANSFERS` | `false` | Moving numbers in from another provider ([PORTING.md](docs/PORTING.md)) |
| `MOVE_OVER_IMPORT` | `false` | Reading a customer's phone system from a spreadsheet ([MOVE-OVER.md](docs/MOVE-OVER.md), part 9) |
| `YEALINK_PHONES`, `YEALINK_FILES_URL` | `off`, empty | Yealink phones ([YEALINK.md](docs/YEALINK.md)) |
| `PHONE_BUTTONS`, `PHONE_BUTTONS_ENGINE` | empty | The desk phones' buttons page: nobody, `all`, or organization ids ([PHONE-BUTTONS.md](docs/PHONE-BUTTONS.md)) |
| `MONITOR_ALERTS` | `off` | Alert email: `off` records only, `staff` sends to Photon alone, `on` ([OPERATIONS.md](docs/OPERATIONS.md) §11) |
| `ALERT_PHONE_OR_SITE` | `false` | Whether a site's last working phone dropping is mailed as the site's problem too |
| `LIVE_911_CHECK` | `report` | What a publish does when the engine's own dial plans would take 911 elsewhere: `report` or `block` (§13) |
| `EMERGENCY_BACKUP_AFTER_S` | `6` | Seconds before a 911 call goes to the second carrier, at sites that have one ([911-SECOND-WAY-OUT.md](docs/911-SECOND-WAY-OUT.md)). No site has one until staff set it |
| `E911_CONFIRM_FIRST` | unset: on in production | A carrier without an API must have confirmed a number's address before 911 uses it |
| `PUBLISH_HOLD` | empty | Organizations nobody publishes for until a planned evening ([DEPLOY.md](docs/DEPLOY.md)) |
| `RETENTION_DELETE` | empty | Which old records are deleted: none by default (§12) |
| `VITE_GATEWAY_ORIGINS` | empty | The gateways the browser softphone may use, set when the web image is built. Empty: no calling in the browser |
| `OIDC_APP_CLIENT_IDS` | empty | PhotonID sign-in in the Android app; empty: pairing codes only ([A3-SIGNIN.md](docs/A3-SIGNIN.md)) |

**In production,** per the deploy records (not read on the host): `NUMBER_TRANSFERS` on since 2026-12-30; `MOVE_OVER_IMPORT`, `YEALINK_PHONES` and `PHONE_BUTTONS` off; `PUBLISH_HOLD` holds one customer until its
911 evening; `VITE_GATEWAY_ORIGINS` names the live engine's gateway. The value of `MONITOR_ALERTS` there is not recorded. The app's calling also needs a gateway set on the instance
(`manage set-gateway`), and adding domains needs the engine's own agent to allow it.

## The documents

**Start with** [ARCHITECTURE.md](docs/ARCHITECTURE.md) (skim the decisions and "Built and not built"), then [DEV.md](docs/DEV.md).

| Document | What it is |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | The design, the numbered decisions and their reasons, what is not known yet |
| [DEV.md](docs/DEV.md) | Development: running, testing, the test host, testing rules, security must-haves |
| **Running it** | |
| [DEPLOY.md](docs/DEPLOY.md) | Deploy, roll back, restore; the runbook for each change on the live engine |
| [OPERATIONS.md](docs/OPERATIONS.md) | Day to day: health, configuration, secrets, kill switches, troubleshooting |
| [LIVE-A.md](docs/LIVE-A.md) | What is installed on the live engine, from records |
| [ENGINE.md](docs/ENGINE.md) | The engines: versions, how a domain is built, and the proof behind each engine change |
| [ENGINE-UPGRADE.md](docs/ENGINE-UPGRADE.md) | Runbook: upgrading FreeSWITCH, coturn and FusionPBX |
| [ENGINE-CHAT-OFF.md](docs/ENGINE-CHAT-OFF.md) | Runbook: SIP text messages and XML DTDs off |
| [STEP5-STAGING.md](docs/STEP5-STAGING.md) | Runbook: proving the monitor on the staging engine; run in part |
| **How a part works** | |
| [911-SECOND-WAY-OUT.md](docs/911-SECOND-WAY-OUT.md) | 911 when a carrier's trunk is dead: the probe and the second carrier |
| [CALL-HANDLING-PLAN.md](docs/CALL-HANDLING-PLAN.md) | Ring time, unanswered calls, voicemail: the design |
| [GDMS.md](docs/GDMS.md) | Grandstream phones: the API, enrollment, removal, taking a phone over |
| [YEALINK.md](docs/YEALINK.md) | Yealink phones (off) |
| [PHONE-BUTTONS.md](docs/PHONE-BUTTONS.md) | The buttons on desk phones (off) |
| [PHONE-PLACE.md](docs/PHONE-PLACE.md) | Noticing a phone that moved; partly built |
| [TELNYX.md](docs/TELNYX.md) | The second carrier: numbers, 911, routing |
| [PORTING.md](docs/PORTING.md) | Moving numbers in (off) |
| [DEMO.md](docs/DEMO.md) | The demo organization and the customer dashboard |
| **The softphones** | |
| [A3-ANDROID.md](docs/A3-ANDROID.md) | The Android app: layout, native modules, contract |
| [A3-SIGNIN.md](docs/A3-SIGNIN.md) | Its sign-in with PhotonID |
| [A3-PUSH.md](docs/A3-PUSH.md) | Waking it for a call |
| [A3-RINGING-AND-911.md](docs/A3-RINGING-AND-911.md) | 911, ringing, missed calls, signing out |
| [ANDROID-RELEASE.md](docs/ANDROID-RELEASE.md) | Making a release, the gateway's certificate pins |
| **Plans and evidence** | |
| [MOVE-OVER.md](docs/MOVE-OVER.md) | Plan: moving a customer over from another provider. The importer (part 9) is built, the rest is not |
| [A1-PLAN.md](docs/A1-PLAN.md) | The build plan of the gateway and the browser softphone, built; cited by the code as the specification |
| [STEP5-PLAN.md](docs/STEP5-PLAN.md) | The same for monitoring, alerts and the PhotonConsole feed |
| [VOICEMAIL-EMAIL-PLAN.md](docs/VOICEMAIL-EMAIL-PLAN.md) | Plan, not built: voicemail by email with transcripts, and its open decisions |
| [SPIKES.md](docs/SPIKES.md) | What was measured on the engine before building |

Suite-wide topics (PhotonID and organizations, conventions, hosting, networks): `ARCHITECTURE.md` and `OPERATIONS.md` in the `photon-suite` repository.
