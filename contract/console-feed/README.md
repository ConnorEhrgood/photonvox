Contract for R1 Step 5 (STEP5-PLAN §3.11, WP2), written 2026-12-11 before the route that serves it (WP10) and before PhotonConsole's poller (§8, GATE 5)

# The PhotonConsole feed

PhotonConsole stops reading FusionPBX itself (`photon_ro` and the shim on CT 600) and reads this feed instead (ARCHITECTURE §14, decision 14).
The feed carries the point keys PhotonConsole's FusionPBX poller writes today, with the same values, so a device converted in place keeps its
points, their history and the rules on them. It adds points per door station now, and per desk phone and app device later.

`GET https://api.vox.photonind.com/integrations/console/v1/phone-systems?timezone=<IANA>`
- **Auth:** `Authorization: Bearer pvx_console_…`, a per-organization `integration_token` with scope `vox:read`, made by the organization's
  admins (`vox.console.manage`) under Settings → PhotonConsole, shown once and revocable.
- **Caching:** `Cache-Control: no-store`; cached 15 s per organization (and timezone); at most 30 requests a minute per token (429 with
  `Retry-After` past it, cached answers included).
- **Refusals:** 401 for no token, an unknown or a revoked one, or an organization the directory removed; 403 for a token of another
  product (PhotonEntry's `vox:entry`, which this one is on PhotonEntry's routes); 400 for a `timezone` none of the organization's sites
  has. "PhotonConsole's side" below says what the reader does about each.
- **Served only from PhotonVox's stored readings** (the monitor's snapshots). Answering never reads an engine.
- **`timezone`** must be one of the organization's sites' timezones; the main site's is the default (the timezone most of the published
  document's users and doors are in). PhotonConsole passes its own site's timezone, so its day and month windows match exactly.
- **The tenant check:** `organization.consoleTenantId` is the organization's directory id, which PhotonConsole's tenant ids are too.
  PhotonConsole refuses a document naming another tenant, when the source is added and on every poll (`points.check_linked`).

## Files

| File | What it is |
|---|---|
| `schema.json` | The JSON Schema (draft 2020-12), with the source rules below |
| `*.sample.json` | Fictional answers: `small-office`, `engine-unavailable`, `with-door`, `two-timezones` |
| `*.records.json` | The fictional engine rows each sample's figures come from (call records, extensions, held numbers, registrations) |
| `*.points.json` | Each sample's golden readings: the device's `config` before the poll, the `trunk_keys` that `trunk_keys_for` gives (what the poller saves), and the readings under those keys in `legacy` and `new` mode, plus the `proposed` ones |
| `points.py` | **The reference mapper**, feed to PhotonConsole readings. PhotonConsole's poller copies it (§8 C4) |
| `figures.py` | The figures worked out in Python from engine rows, with PhotonConsole's semantics: what PhotonVox's usage SQL (WP5) must equal |
| `check.py` | The rules JSON Schema cannot say (the tenant id, an ok source that is fresh, counts that must agree, no IPv4 or IPv6 address and no full number, the windows) |
| `invalid/` | Invalid answers, each a valid sample with one defect; `invalid/index.json` says what is wrong and which check refuses it |

The test is `api/tests/unit/test_console_feed_contract.py` (`cd api && ~/.venvs/photonvox/bin/python -m pytest tests/unit/test_console_feed_contract.py`).
The route that serves it (WP10) is `api/app/routes/console.py`, built by the pure `api/app/monitor/feed.py`: `tests/unit/test_console_feed.py`
makes each sample here, exactly, from the stored readings it describes, and `tests/api/test_console_feed_api.py` (on LXC 800) validates
every answer the route makes, driven by the real monitor, against `schema.json` and `check.py` and maps it with `points.py`.

**Checking one answer by hand** (one fetched with `curl` into `answer.json`; neither `check.py` nor `points.py` has a command of its own):

```
cd contract/console-feed && ~/.venvs/photonvox/bin/python -c '
import json, sys, jsonschema, check, points
body = json.load(open(sys.argv[1]))
jsonschema.Draft202012Validator(json.load(open("schema.json")), format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate(body)
print(check.invariants(body) or "valid, and check.py finds nothing wrong")
for r in points.readings_for(body, {"trunk_keys": points.trunk_keys_for(body), "ext_mode": "legacy"}):
    print(r["key"], r["value"])
' /path/to/answer.json
```

`validate` raises on the first schema error; `check.invariants` lists the rules broken, as sentences; the readings are what PhotonConsole
would write (`"ext_mode": "new"` and `"proposed_points": True` show the others).

## The document

```
{contract: "photonvox.console-feed/v1", organization: {id, name, consoleTenantId}, generatedAt,
 sources: {engine, usage, gdms: {state, collectedAt}},
 phoneSystems: [{id, name, status, windows: {timezone, dayStart, monthStart},
                 totals: {cdrCount7d, enabledExtensions, totalExtensions, registeredExtensions, activeCalls, concurrentCallsPeakMonth},
                 extensions: [{extension, siteId, kind, enabled, registered, registrations: {fixed, soft, app}, monitored, verdict, since}],
                 trunks: [{id, engineGatewayId, name, minutesToday, minutesMonth, minutesMonthInbound, minutesMonthOutbound,
                           inboundAttribution, channelsInUse, channelsPeakMonth}],
                 phones: [{id, kind, name, siteId, extension, registered, online, verdict, lastSeenAt}],
                 sites: [{id, name, phonesTotal, phonesOffline, outage}],
                 problems: [{code, severity, message, siteId, since}]}]}
```

**Null means "not known", never false or zero.** PhotonConsole then writes no reading, and its stale rule fires instead of a false alarm.

**Each figure has a source, and a figure whose source is not `ok` is null** (the schema enforces this, and `points.py` ignores such a figure
even when it is present). **An `ok` source is fresh at `generatedAt`:** its `collectedAt` is at most its window before it (1 s of slack for
times written to the second). `check.py` refuses an `ok` source older than that, and `points.py` treats one as not ok, so a stale snapshot
labeled `ok` never reaches PhotonConsole as a current reading:

| Source | Its figures | `ok` when |
|---|---|---|
| `engine` | `registered`, `registrations`, `registeredExtensions`, `activeCalls`, `channelsInUse`, the phones' `registered`, the sites' `phonesOffline` and `outage`, and the proposed `alert_count` and `alert_worst`. Verdicts read `unknown` | the phone systems' last `live` read is at most 60 s old |
| `usage` | `windows`' starts, `cdrCount7d`, `enabledExtensions`, `totalExtensions`, `concurrentCallsPeakMonth`, `enabled`, the trunks' minutes and `channelsPeakMonth` | computed at most 600 s (10 minutes) before; it runs every 300 s |
| `gdms` | the phones' `online` | Step 4; `not_connected` until then (its window comes with Step 4) |

`stale` means PhotonVox has not read the source for longer than its freshness window (its monitor is behind or stopped). `unavailable` means
the last attempts failed, or it was never read. While the engine cannot be seen, problems are neither opened nor closed, and the customer is
never told their phones are down: that is Photon's problem (STEP5-PLAN decision 7).

**Field notes:**
- **`phoneSystems`** is an array so a later release can hold more. Today it holds at most one (decision 4: `phone_system.tenant_id` is
  unique). Its `name` is the organization's name, since a phone system has no name of its own.
- **`extensions[]`** lists every extension in `v_extensions` (the whole domain, as the legacy counts do), plus any extension of the published
  document not there yet (its `enabled` then null), plus any other extension of the domain with a registration, such as one deleted while its
  phone's registration has not expired (kind `other`, `enabled` null; the `with-door` sample's 120). PhotonConsole lists and counts that last
  kind today, so `ext_<n>_registered` and `registered_extension_count` stay equal. An extension outside the document has kind `other`, a null
  `siteId`, `monitored` false and a null verdict.
- **`registered`** follows PhotonConsole's rule exactly: true when some registration on the extension, of any class, is registered and its raw
  ping status is `Reachable`.
- **`registrations`** counts them by class (decision 6): `fixed` (desk, door and unknown User-Agents), `soft` (known softphones) and `app`
  (the PhotonVox app). The mapper can then apply another rule later.
- **`phones[]`** holds door stations only before Step 4, with ids equal to their endpoint ids (32 hex). Step 4 adds desk phones and A1 adds app
  devices, under their own ids.
- **`trunks[].name`** is "PhotonVox Trunking" for the only trunk or the first the instance's routing names, and "PhotonVox Trunking
  (<key>)" for the others: the name PhotonConsole gives a trunk's points when it creates them.
- **`trunks[].id`** is the upstream's key or the own gateway's key (`htc`). `engineGatewayId` is `upstreams.gateway_uuid(instance, key)` or
  the `own_gateways` value, used once for PhotonConsole's key map (§8 C6).
- **`sites[]`** lists every site with an extension, a phone or a problem (a site whose 911 address was rejected may have no extension
  yet), the published document's sites first, in the order PhotonVox stores them (by site id), then any others.
- **`sites[].phonesTotal`** counts the site rule's endpoints: monitored users and doors, leaving out those never seen and app-only ones
  (STEP5-PLAN §3.5).
- **`sites[].outage`** is the site's state now (STEP5-PLAN §3.5): true while all of `phonesTotal` are offline, at least 2, and they went
  offline together. Its one `site_offline` problem opens with it. When a phone comes back, `outage` turns false at once, while the problem
  stays in `problems[]` (cleared) until it closes after `RECOVER_AFTER`. So `outage` true always has its problem, but the problem can outlive
  it.
- **`sites[].phonesOffline` and `outage`** are null together: while the engine source is not ok, and also while the engine is seen but the
  site's state is `unknown` (an engine event holds, such as the grace after an engine restart, or one of its endpoints reads unknown). Writing
  `outage: false` then would be saying something not known.
- **`problems[]`** holds the customer kinds of STEP5-PLAN §3.7, worst first, then the oldest: `site_offline`, `phone_offline`,
  `engine_down`, `trunk_trouble`, `emergency_route_down` (WP1's: 911 calls will not go through, Photon's emergency carrier line being
  down), `emergency_call`, `emergency_address_invalid`, and `fraud_breaker` (reserved, Step 2). The open ones, and those back to normal
  while they wait out `RECOVER_AFTER`. Severity is `error`, `warning` or `info` (the web's tones); `info` is a 933 call, the 911 address
  check, which needs no one's attention.
- **No address and no full number, anywhere.** Messages and names (the organization's, a site's, a door's label) never carry an address
  (IPv4 or IPv6), and show an outside number by its last 4 digits only (a date such as 2026-12-10 is not a number). PhotonVox masks a
  name as it masks a message: a door labeled "Intercom 192.168.1.50" reads "Intercom …".
- Photon's platform health (instances, upstreams, GDMS, the breaker) never rides on an organization's `vox:read` token. It is a later feed
  with its own scope, `vox:platform:read` (STEP5-PLAN §9 7g).

## How the figures are worked out

PhotonConsole's semantics (photon `api/app/pollers/fusionpbx.py`), as `figures.py` states them in code. PhotonVox's usage SQL (WP5) must equal
`figures.py` on the samples' records; the comparison week then checks it against the old poller on real data.

- **`cdrCount7d`:** every `v_xml_cdr` row of the domain with `start_stamp > now() - interval '7 days'`. No leg filter and unanswered calls
  included, unlike the dashboard's `coalesce(leg, 'a') = 'a'`.
- **`enabledExtensions` / `totalExtensions`:** `v_extensions` rows with `enabled = 'true'` / all of them.
- **The windows:** `date_trunc('day'|'month', now() at time zone tz) at time zone tz` for the timezone asked for. Where clocks change at
  midnight (Havana, Santiago), Postgres reads a midnight that does not exist with the offset in force before the jump, and a midnight that
  happens twice with the offset in force after it; `figures.local_midnight` and `check.py` follow that rule.
- **`concurrentCallsPeakMonth`:** over the rows with `start_stamp >= monthStart` and `end_stamp` set, +1 at each start and −1 at each end,
  ends first on a tie, then the highest running total. Rows, not calls: a call recorded with a b-leg counts twice, as today.
- **Trunk minutes:** `round(sum(billsec) / 60, 1)` over the trunk's rows with `billsec > 0` since `dayStart` (today) or `monthStart` (the
  month, and the month split by `direction`). **PhotonConsole rounds in Python**, `round(float(seconds) / 60, 1)`, which is half to even on an
  exact tie (1215 s is 20.2). Postgres' `round()` would say 20.3, so PhotonVox rounds in Python too.
- **A trunk's rows:**
  - **outbound:** `direction = 'outbound'`, `last_app = 'bridge'` and `last_arg like 'sofia/gateway/<engineGatewayId>/%'`, as today;
  - **inbound** (`inboundAttribution: dialed_number_carrier`): `direction = 'inbound'`, the **a-leg** (`coalesce(leg, 'a') = 'a'`), and the
    number the caller dialed is one of the organization's `HeldNumber`s whose `carrier` is the trunk's id. The dialed number is
    `caller_destination` (the number as dialed), else `destination_number` (which the inbound route may have rewritten to an extension), each
    cut to its last 10 digits, the first that is a held number.

  PhotonConsole matched inbound calls by the carrier's source address (`network_addr`). That column is withheld from PhotonVox (GATE 1c),
  and only the carrier's own leg had that address. A b-leg toward a phone carries the dialed number too, so the a-leg rule keeps its minutes
  from counting twice. This is the same as today for HUEPC, where HTC is the only carrier.
- **`channelsPeakMonth`:** the peak sweep limited to the trunk's rows.
- **`activeCalls` and `channelsInUse`** come from the last `live` read. A leg is a trunk leg when vox-agent flags it as a gateway leg or its
  profile is one of the instance's `monitor.trunk_profiles`. `channelsInUse` is null until agent 0.3.0 (whose channels carry their
  `profile`) and `trunk_profiles` are in place.

## The points (`points.py`)

`readings_for(body, config)` returns PhotonConsole `PointReading`s as dicts (`key`, `value`, `data_type`, `display_name`, `unit`). `config`
is the PhotonConsole device's `config`: `trunk_keys`, `ext_mode` (`legacy`, the default, or `new`), `proposed_points` (false by default) and,
only if an organization ever has several phone systems, `phone_system_id`.

| PhotonConsole key (unchanged) | From | Semantics (PhotonConsole `pollers/fusionpbx.py`) |
|---|---|---|
| `ext_<slug>_registered` | `extensions[].registered` | slug: every character that is not a letter or digit becomes `_`, then leading and trailing `_` go (`*97` → `97`). **Legacy mode** (the default, and the comparison week's) writes it only for an extension with a registration (`fixed + soft + app > 0`), exactly as today. **New mode** also writes false for a monitored extension with none whose `verdict` is known. While the verdict reads `unknown` (the rules hold it: after an engine restart every registration collapses at once while the engine source stays ok) it writes nothing there, as legacy mode does, so PhotonConsole's rules see no false alarm. Connor chooses the mode at the switch (STEP5-PLAN §9 7c) |
| `registered_extension_count` | `totals.registeredExtensions` | the number of true. **Missing from ARCHITECTURE §14; kept** |
| `enabled_extension_count`, `total_extension_count` | `totals` | `v_extensions` with `enabled = 'true'` / all. **`total_` is missing from §14; kept** |
| `cdr_count_7d` | `totals.cdrCount7d` | every row in a rolling 7 days, no leg filter, unanswered calls included |
| `concurrent_calls_peak_month` | `totals.concurrentCallsPeakMonth` | the sweep, then the higher of it and `activeCalls` (calls in progress are not in the records yet). Left out when the sweep is null |
| `active_call_count` | `totals.activeCalls` | left out when null. Production has no baseline: the old shim reports no channels |
| `trunk_<key>_minutes_today` / `_month` / `_month_inbound` / `_month_outbound` | `trunks[]` | as above; unit `min`; rounded to 0.1 |
| `trunk_<key>_channels_in_use` | `channelsInUse` | left out when null |
| `trunk_<key>_channels_peak_month` | `channelsPeakMonth` | the higher of it and `channelsInUse` |
| new: `phone_<id>_registered`, `phone_<id>_online` | `phones[]` | only when not null; `registered` false only while the phone's `verdict` is known (not in the engine hold above); `online` only once GDMS is `ok`. At most 49 characters |
| proposed: `site_<id>_outage`, `site_<id>_phones_offline`, `alert_count`, `alert_worst` | `sites[]`, `problems[]` | with `proposed_points` only, and only while the engine source is ok: problems are neither opened nor closed while the engine is not seen, so a count would read as a fresh all-clear. `<id>` is the site's uuid without dashes; `alert_worst` is `none`, `info`, `warning` or `error`. The PhotonBoard precedent, for PhotonConsole's own rules |

- **`<key>`** is PhotonConsole's own trunk key (`sip`, `sip2`, …) from `config.trunk_keys[trunks[].id]`. **The poller calls
  `trunk_keys_for(body, config)` first**: it keeps every saved key and gives a trunk without one the next free of `sip`, `sip2`, `sip3`… in
  the order of the trunks' ids. The poller saves the result when it changed and passes it to `readings_for` as `trunk_keys`. `readings_for`
  writes a trunk's points only under a saved key, so a poller that skips the step writes nothing for a new trunk, never another trunk's
  figures under a key with history. A key stays taken after its trunk goes, so a later trunk never inherits another's history. Two trunks
  with the same key raise `FeedError`. At the conversion, `trunk_keys` is seeded from the old device's `trunks[].gateway_uuid` matched to
  `engineGatewayId` (§8 C6).
- **Display names** are the old poller's (`Calls (7 days)`, `<trunk name> Minutes Today`, `Extension 101 Registered`, `Total SIP
  Registrations`…). PhotonConsole sets a point's name only when it creates the point, so a converted device keeps its old names. A name is at
  most `Point.display_name`'s 200 characters: a long site, door or trunk name is cut, ending in `…`, and the label after it is kept. (A name
  too long for the column would fail the device's whole poll, every time, until renamed.)
- **A key is written once per fetch**: the first wins, as PhotonConsole's `sync_device` skips a repeat. No key is longer than `Point.key`'s
  100 characters. A value of the wrong type is not written.
- **The tenant check:** `check_linked(body, tenant_id)` refuses a document whose `consoleTenantId` is missing or names another tenant.
  `readings_for` refuses another contract version. Both raise `FeedError`, whose words are meant for the person who set the source up.

## PhotonConsole's side (not built)

The feed is served; PhotonConsole (the `pol` repository) does not read it yet and still polls FusionPBX itself. What a reader does with each answer:

| Status | When | PhotonConsole |
|---|---|---|
| 200 | A document. `phoneSystems` is empty while the organization has no phone system | `check_linked`, then the readings; none for an empty list |
| 400 | `timezone` is not one of the organization's sites' timezones (the detail lists them) | Ask without `timezone` (the main site's), and say so on the source: "PhotonVox has no site in <timezone>" |
| 401 | No token, an unknown or revoked one, or an organization the directory removed | "PhotonVox refused the token. Make a new one in PhotonVox (Settings → PhotonConsole connection)." |
| 403 | A token of another product (PhotonEntry's) | "This token is for another product. Make one in PhotonVox under Settings → PhotonConsole connection." |
| 429 | More than 30 a minute on this token | Wait `Retry-After` (30 s); nothing is written meanwhile |
| 5xx, a timeout | PhotonVox is down or restarting | The next poll; the stale rule fires on its own |

Null means not known: no reading is written for it, never false or 0. What the change there consists of:
- **C1** `photonvox` in `IntegrationType` and `DeviceType`, and the migration adding both enum values (outside a transaction).
- **C2** `PHOTONVOX_URL` (`https://api.vox.photonind.com`, through the shared Caddy; https only).
- **C3** a `photonvox` source in the catalog and its creation: the token checked with one fetch and `check_linked`, kept encrypted, never
  returned.
- **C4** the poller: this feed with the device's site's timezone, `check_linked` on every poll, `trunk_keys_for` then `readings_for` (this
  folder's `points.py`, copied verbatim; `ext_mode` legacy by default), no reading written for a null, polled at most every 60 s.
- **C5** the web's source picker and labels.
- **C6** a week side by side on HUEPC's tenant, every difference sorted as timing, intended (the list below) or unexplained; then the
  existing `photon_pbx` device converted **in place**, so its points keep their ids, history and rules.
- **C7** Done when seven days pass with no unexplained difference.
- **C8** afterwards, each CT 600 command approved on its own: `photon_ro`, its `pg_hba` line, the shim and its firewall rule and grant go;
  PhotonConsole's FusionPBX poller goes.

## What differs from the old poller

These are the comparison week's **intended** differences (STEP5-PLAN §8 C6); anything else is unexplained and must not happen:
- `ext_*` in new mode: false for a monitored extension with no registration and a known verdict, where the old poller wrote nothing.
- Registrations on every profile, where the old shim read only `internal`.
- Inbound minutes by the dialed number's carrier, where the old poller used `network_addr`. A number Photon does not hold for the
  organization counts on no trunk.
- `active_call_count` and `trunk_<key>_channels_in_use` have no production baseline (the production shim reports no channels).
- `concurrent_calls_peak_month` and `trunk_<key>_channels_peak_month` take the higher of the call-record sweep and `activeCalls` /
  `channelsInUse`. The old poller's code does the same, but in production it never had a live count, so its peaks are the sweep alone. While
  calls in progress set a new high for the month (common early in a month), the new device reads higher until those calls end and the sweep
  catches up.
- Display names of trunk points created after the switch use the feed's trunk name.
