Proposal for PhotonConsole (STEP5-PLAN §8, written for WP10 on 2026-12-12): nothing in `~/projects/photon` is changed by Step 5; this waits for Connor's go-ahead (GATE 5)

# PhotonConsole reads PhotonVox's feed (the proposal)

PhotonConsole stops reading CT 600 itself (the `photon_ro` login and the shim on port 8780) and reads PhotonVox's feed instead
(ARCHITECTURE §14). This file says what PhotonVox now serves (WP10, deploy checkpoint C) and the change PhotonConsole would make to use
it. It follows STEP5-PLAN §8 and refines it with what was built; where they differ, this file is the newer word. The PhotonConsole facts
below were read on 2026-12-12 from branch `photonconsole` (head 9c41c68), read only.

## 1. What PhotonVox serves (built in WP10)

| | |
|---|---|
| Address | `GET https://api.vox.photonind.com/integrations/console/v1/phone-systems[?timezone=<IANA>]`, through the shared Caddy, never a compose service name |
| Token | `Authorization: Bearer pvx_console_…`: scope `vox:read`, one organization's, made by its admins under Settings → PhotonConsole connection (`vox.console.manage`), shown once, kept as a SHA-256 hash, revocable. A PhotonEntry token (`pvx_entry_…`) is refused here, and this one on PhotonEntry's routes |
| Answer | `photonvox.console-feed/v1` (`schema.json`, this folder), `Cache-Control: no-store`. Made only from what PhotonVox's monitor stored: answering never reads an engine |
| Freshness | Cached 15 s per organization and timezone. The engine source is `ok` while the last `live` read is at most 60 s old at `generatedAt`; the usage figures while at most 600 s old. A figure whose source is not `ok` is null |
| `timezone` | One of the organization's sites' timezones (the main site's by default). It sets the day and month windows of the minutes and the month's peaks |
| Limit | 30 requests a minute per token (cached answers count) |
| Audit | The token's first use each day is in the organization's PhotonVox audit log |

**What it answers, and what PhotonConsole does about each:**

| Status | When | PhotonConsole |
|---|---|---|
| 200 | A document. `phoneSystems` is empty while the organization has no phone system | `check_linked`, then the readings; none for an empty list |
| 400 | `timezone` is not one of the organization's sites' timezones (the detail lists them) | Ask without `timezone` (the main site's), and say so on the source: "PhotonVox has no site in <timezone>" |
| 401 | No token, an unknown or revoked one, or an organization the directory removed | "PhotonVox refused the token. Make a new one in PhotonVox (Settings → PhotonConsole connection)." |
| 403 | A token of another product (PhotonEntry's) | "This token is for another product. Make one in PhotonVox under Settings → PhotonConsole connection." |
| 429 | More than 30 a minute on this token | Wait `Retry-After` (30 s); nothing is written meanwhile |
| 5xx, a timeout | PhotonVox is down or restarting | The next poll; the stale rule fires on its own |

**Facts of the document PhotonConsole relies on** (README, "The document"; `check.py`):
- `organization.consoleTenantId` is the organization's directory id, which is PhotonConsole's tenant id.
- Null means not known: no reading is written, never false or 0. A site's `phonesOffline` and `outage` are null while the engine source
  is not ok and while PhotonVox's rules hold the site (an engine restart's grace).
- `extensions[]` lists every `v_extensions` row, every extension of the published document, and any other extension with a registration,
  as the FusionPBX poller lists them. `phones[]` holds door stations only until Step 4 (desk phones) and A1 (app devices) add theirs under
  their own ids, so no point ever changes identity.
- `trunks[]` names each carrier trunk: "PhotonVox Trunking" for the only one, or the first the instance's routing names; "PhotonVox
  Trunking (<key>)" for the others. A converted device keeps its old point names (PhotonConsole names a point when it creates it).
- `problems[]` holds the organization's own problems as PhotonVox's Dashboard says them: `site_offline`, `phone_offline`, `engine_down`,
  `trunk_trouble`, `emergency_route_down`, `emergency_call` (a 933 call, the 911 address check, is `info`), `emergency_address_invalid`;
  `fraud_breaker` is reserved. Photon's own (an engine PhotonVox cannot see, an upstream down) never ride on an organization's token.
- `sources.gdms` reads `not_connected` until Step 4 puts desk phones in `phones[]`.

## 2. The change in PhotonConsole

Branch `photonconsole`; its next migration is 0034. It copies the PhotonBoard source's recipe (`api/app/sources.py`'s docstring;
`api/app/pollers/photonboard.py`, `api/app/api/routes/integrations.py` `_validated_photonboard`).

- **C1, enums.** `PHOTONVOX = "photonvox"` in `IntegrationType` and `DeviceType` (`api/app/models/enums.py`), and migration
  `0034_photonvox_source` adding both Postgres enum values with `ALTER TYPE … ADD VALUE IF NOT EXISTS` outside a transaction (0026's
  pattern). A new value cannot be used in the transaction that added it, so the conversion (C6) is a later, separate step. The existing
  `photon_pbx` type (labeled "PhotonVox" since 0027) stays until C8.
- **C2, configuration.** `settings.photonvox_url` (`PHOTONVOX_URL`, e.g. `https://api.vox.photonind.com`), refused in `config.py`'s
  problems unless it starts with `https://` ("an integration token is sent to it"), as `photonboard_url` is.
- **C3, the catalog and creating a source.**
  - `SourceType("photonvox", "PhotonVox", "Phones, door stations, calls and outside lines, as PhotonVox monitors them.", …,
    needs_photonvox=True)` in `sources.CATALOG`, listed only when `photonvox_url` is set; staff only for the comparison week (C6), then
    as Connor decides (STEP5-PLAN §9 7d).
  - `"photonvox"` in `IntegrationCreate`'s Literal; a `create_integration` branch copied from PhotonBoard's, with
    `_validated_photonvox(token, tenant_id)`: fetch once, `check_linked`; 401 or 403 is a 400 "PhotonVox rejected the token"; anything else
    a 502.
  - The token is stored Fernet-encrypted in `secret_enc` and never returned. `allow_redirects=False`, a 10 s timeout. Added to
    `_user_key_guard` and to the sync right after creation.
- **C4, the poller** (`api/app/pollers/photonvox.py`), registered in `POLLER_REGISTRY` as `DeviceType.PHOTONVOX`:
  - `fetch_document(token, timezone)`: `GET {photonvox_url}/integrations/console/v1/phone-systems?timezone=<the device's site's
    timezone>`; on a 400 for the timezone, once more without it. A body whose `contract` is not `photonvox.console-feed/v1` is refused.
  - `check_linked(body, device.integration.tenant_id)` on every poll.
  - `trunk_keys_for(body, device.config)` first; when it changed, the device's `config["trunk_keys"]` is saved; then
    `readings_for(body, config)`. Both are `contract/console-feed/points.py`, copied verbatim (as `photonvox_points.py`, its docstring
    naming the PhotonVox commit it came from); `ext_mode` defaults to `legacy`.
  - Polled no more often than every 60 s (the feed changes every 15 s at most; 30 a minute is the token's ceiling).
  - Errors meant for people are a `PhotonVoxError(RuntimeError)` subclass, shown word for word (the table in §1).
  - Unit tests run `readings_for` on copies of the four samples and compare with their `*.points.json` golden files, in both `ext_*`
    modes, and run `check_linked` against another tenant.
- **C5, web.** `AddSourceModal` gains the kind (in `TAKES_KEY`: it takes a pasted token) and `labels.ts` its words.
- **C6, the side-by-side week, then the switch in place.**
  - A trial `photonvox` source on HUEPC's tenant, beside the existing `photon_pbx` device (a different device, so the same keys never
    collide), polled with HUEPC's site's timezone.
  - A compare script reads both devices' latest readings key by key, hourly, and sorts every difference: **timing** (within the feed's
    `collectedAt` lag), **intended** (README, "What differs from the old poller": `ext_*` in new mode, every profile rather than
    `internal`, inbound minutes by the dialed number's carrier, `active_call_count` and `channels_in_use` with no production baseline, the
    peaks that take the live count), and **unexplained**, which must be zero for the week.
  - Then a staff command converts the existing `photon_pbx` integration and its FUSIONPBX device **in place**: type and `device_type`
    become `photonvox`, `managed` stays true unless Connor says otherwise, `secret_enc` becomes the token, and `config["trunk_keys"]` is
    seeded from the old device's `trunks[].gateway_uuid` matched to the feed's `trunks[].engineGatewayId`. The trial source is then
    deleted. Rules, conditions, automation checks, derived inputs and readings all reference `point.id`, so a new device would orphan
    Hickory's history and rules.
- **C7, done when (GATE 5).** Seven days with no unexplained difference; the converted device's points keep their ids and history.
- **C8, afterwards**, each CT 600 command approved on its own: remove `photon_ro` and its `pg_hba` line, and the `photon-fpbx-shim`
  service, its 8780 iptables rule and its mgmtnet grant (the 5432 rule and grant stay: `photonvox_ro` and `photonvox_rw` use them). In
  PhotonConsole: the `FUSIONPBX_*` environment and the FusionPBX poller's code; the enum values stay.

## 3. For Connor (STEP5-PLAN §9)

- **GATE 5:** the go-ahead for C1–C5 and their deploy, then the trial week, then the conversion, then C8.
- **7c:** `ext_<n>_registered` in legacy mode (only extensions with a registration, as today) or new mode (also false for a monitored
  extension with none) at the switch; and whether it counts app devices once A1 registers them (`registrations.app`). During an engine
  hold (FreeSWITCH restarts and every registration collapses, while the engine source stays ok and the rules hold the sites unknown),
  every verdict reads `unknown`: new mode then writes nothing for an extension with no registration, as legacy mode does, and neither
  mode writes a door station's `phone_<id>_registered` false; a false there would set off PhotonConsole's own rules. In both modes
  `registered_extension_count` reads what was registered (0 at the collapse), as the old poller would.
- **7d:** whether the PhotonVox source stays staff-managed after the switch.
- **7g:** a `vox:platform:read` feed for Photon's own PhotonConsole organization (engines, upstreams, GDMS, the breaker), now or later.
  None of it rides on an organization's `vox:read` token.
- **The token for HUEPC:** an admin of Hickory (or Photon staff) makes it in PhotonVox under Settings → PhotonConsole connection once
  checkpoint C is deployed, and hands it to whoever sets up the trial source.
