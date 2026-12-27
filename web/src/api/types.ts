// The shapes the PhotonVox API returns (api/app/routes). Kept by hand next to the routes they describe.
import type { PhonesCard, Sources, Trouble } from './monitor'
import type { YealinkFacts } from './yealink'

export type Role = 'user' | 'admin' | 'owner'
export type Scope = { all: true } | { sites: string[] }

/** An organization the signed-in person has access to, as /me says it. Partner staff (integrators) see every customer of their partner, `source: 'partner'`. */
export interface TenantAccess {
  id: string
  name: string
  /** The organization's address in every Photon product, /org/<slug>/ (from the directory); its former ones redirect. */
  slug?: string | null
  former_slugs?: string[]
  status: string
  partner_id: string | null
  role: Role
  scope: Scope
  source: 'direct' | 'partner'
  expires_at: string | null
  capabilities: string[]
  /** What is switched on for this organization and not for every one: `phone_buttons` (docs/PHONE-BUTTONS.md), `number_transfers` (docs/PORTING.md). Left out when nothing is. */
  features?: string[]
}

export interface Me {
  id: string
  name: string
  email: string
  /** Photon staff (the directory's platform administrators and partner Photon's members): the Platform pages. */
  is_staff: boolean
  is_platform_admin: boolean
  /** What is switched on for Photon staff's own pages: `number_transfers` (docs/PORTING.md). Left out when nothing is. */
  features?: string[]
  tenants: TenantAccess[]
}

export interface Site {
  id: string
  slug: string
  name: string
  address: string
  timezone: string
}

export interface Member {
  person_id: string
  name: string
  email: string
  role: Role
  scope: Scope
  source: 'direct' | 'partner'
  pending: boolean
}

export interface PlatformOrganization {
  id: string
  name: string
  status: string
  plan_key: string
  home_region: string
  partner_id: string | null
  products?: string[]
}

export interface DirectoryStatus {
  cursor: number
  last_pull_at: string | null
  last_ok_at: string | null
  last_error: string | null
}

export const ROLE_LABEL: Record<Role, string> = { user: 'User', admin: 'Admin', owner: 'Owner' }

export const scopeText = (s: Scope, siteNames: Record<string, string> = {}): string =>
  'all' in s ? 'Whole organization' : s.sites.map((id) => siteNames[id] ?? 'a site').join(', ')

// ---- the phone system (api/app/routes/phone_system.py) ----

export interface Problem { path: string; code: string; message: string }

export type PhoneSystemStatus = 'new' | 'publishing' | 'ready' | 'failed' | 'changed'

/** Where a user's calls ring (docs/A1-PLAN.md D10): every phone and app at once (the default), the PhotonVox app only, or desk phones only. */
export type Ring = 'everywhere' | 'app' | 'desk'
/** Where an unanswered call goes in a call rule: a target, or {hangup: true} (the call ends). Only valid inside CallRules. */
export type CallOutcome = DraftTarget | { hangup: true }
/** What happens to a call nobody picks up (docs/CALL-HANDLING-PLAN.md): how long the phones ring and where it goes then; each part absent until set. `no_answer` also
 *  covers a busy line, Do Not Disturb and a phone that is off, until `busy` or `offline` says otherwise. On the organization, a site or a person; the most specific wins. */
export interface CallRules { ring_seconds?: number | null; no_answer?: CallOutcome | null; busy?: CallOutcome | null; offline?: CallOutcome | null }
export interface DraftUser { name: string; site: string; extension: string; email?: string; direct_number?: string; show?: 'site' | 'direct'; voicemail?: boolean; caller_id?: string | null; ring?: Ring; call_rules?: CallRules | null; emergency_backup?: EmergencyBackup }

/** The document being built (api/app/document/model.py). A target is one of {user}, {group}, {menu}, {voicemail}. */
export type DraftTarget = Record<string, string>
export interface DraftNumber { site: string; open: DraftTarget; closed?: DraftTarget | null; hours?: string | null }
export interface DraftGroup { members: string[]; strategy?: 'simultaneous' | 'sequence'; ring_seconds?: number; then?: DraftTarget | null }
export interface DraftMenu { greeting: string; options: Record<string, DraftTarget>; timeout?: DraftTarget }   // none: the call ends (an adopted menu, decision 32)
export interface DraftHours { week: Partial<Record<'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun', string[]>>; holidays?: 'none' | 'us-federal' }
/** A door station (PhotonEntry's intercom): whatever it dials rings `open` (or `closed` after hours); never a menu or voicemail. */
/** A paging group: dialing its extension speaks one way through every member's phone at once. */
export interface DraftPage { name: string; site: string; extension: string; members: string[] }
export interface DraftDoor { name: string; site: string; extension: string; open: DraftTarget; closed?: DraftTarget | null; hours?: string | null }
export interface DraftSite { emergency_location: string; emergency_number: string; caller_id: string; hours?: string | null; unreachable?: 'voicemail' | 'none'; outside_prefix?: '8' | '9' | null; call_rules?: CallRules | null; emergency_backup?: EmergencyBackup }
/** A second way out for 911 (docs/911-SECOND-WAY-OUT.md): set by Photon staff, kept by the server whatever a page saves. Absent: none. */
export interface EmergencyBackup { carrier: string; number: string; leads: boolean }
export interface Draft {
  version: 1
  voice?: string
  sites?: Record<string, DraftSite>
  hours?: Record<string, DraftHours>
  numbers?: Record<string, DraftNumber>
  menus?: Record<string, DraftMenu>
  groups?: Record<string, DraftGroup>
  users?: Record<string, DraftUser>
  boxes?: Record<string, { name: string; email?: string | null; number?: number }>   // the number is the server's: a box keeps it for as long as it exists
  doors?: Record<string, DraftDoor>
  pages?: Record<string, DraftPage>
  calling?: Record<string, unknown>
  features?: Record<string, boolean>
  call_rules?: CallRules | null          // the organization's default for unanswered calls
}

/** What the draft holds that the phones do not have yet, against the version running now (the API compares them). `users`: added or changed; `added`: the new ones among them. */
export interface Unpublished {
  changed: boolean; users: string[]; added: string[]; removed: { key: string; name: string; extension: string }[]
  /** The other parts of the phone system that differ (a publish sends the whole draft): "menus", "numbers", "groups"... Absent from an API that does not say. */
  other?: string[]
}

/** GET /phone-system/users/{key}/removal: whether the user may be taken out of the draft and, if not, the API's own sentence (and its code, for the next step to offer). */
export interface UserRemoval { ok: boolean; code: '' | 'user_not_removable' | 'safety_user' | 'user_has_phone' | 'user_in_use' | 'voicemail_not_empty' | 'not_allowed_change'; reason: string; note?: string }

export interface PhoneSystemSummary {
  id: string
  status: PhoneSystemStatus
  domain: string
  instance: string
  published_version: number | null
  /** Photon staff hold this organization's changes until a maintenance: the sentence to show; nothing can be published meanwhile. Null or absent: not held. */
  held?: string | null
  /** Taken over in place (decision 32): where calls ring can't be changed there yet (docs/A1-PLAN.md D11). */
  adopted: boolean
  /** A customer's spreadsheet can be read into the draft (docs/MOVE-OVER.md; the API's MOVE_OVER_IMPORT). Absent or false: not offered. */
  move_over?: boolean
  /** The engine serves the PhotonVox app (its instance has a gateway): only then is where calls ring a choice (D10; A1 lands dormant). */
  apps: boolean
  draft: Draft
  draft_updated_at: string
  /** Absent from an API that does not say (then nothing is marked as waiting). */
  unpublished?: Unpublished
  problems: Problem[]
  /** Worth knowing, never stops a publish (an existing target that sends callers to a switched-off voicemail box). */
  notes?: Problem[]
  drift: { checked_at: string | null; changed: number; missing: number; extra: { table: string; uuid: string; label: string }[] }
}

export interface Version {
  number: number
  state: 'queued' | 'publishing' | 'ready' | 'failed' | 'superseded'
  note: string
  error: string
  created_by: string
  created_at: string
  published_at: string | null
  checks: { passed: number; total: number; failed: { kind: string; number: string; expected: string[]; got: string | null }[] }
}

/** A connection token another Photon product reads with (api/app/tokens.py): PhotonEntry's (`vox:entry`) or PhotonConsole's (`vox:read`);
 *  `token` only in the answer that made it. */
export interface IntegrationToken { id: string; label: string; scope: string; hint: string; created_at: string; revoked_at: string | null; last_used_at: string | null
  /** When it stops working; null for one made before tokens had an end date (it keeps working). */
  expires_at: string | null
  warnings: ('ended' | 'ending' | 'no_end' | 'unused')[]; token?: string }
export type EntryToken = IntegrationToken

export interface Template { key: string; name: string; description: string }

/** A row of people as the API read it. `errors`: its problems by column (a direct number's is `direct_number`); absent from an API that does not say. With `strict` a
 *  row with a problem refuses the whole request: 422 `{code: 'rows_need_attention', rows: ImportRow[]}`. */
export interface ImportRow { line: number; id: string; user: DraftUser; problems: string[]; errors?: { field: string; message: string }[] }

export interface EmergencyAddress { street: string; unit: string; city: string; state: string; zip: string }

export interface EmergencyState {
  locations: { id: string; site_id: string; key: string; address: EmergencyAddress; status: 'pending' | 'validated' | 'rejected'; note: string }[]
  numbers: { number: string; status: 'unconfirmed' | 'requested' | 'confirmed'; location_id: string | null; confirmed_at: string | null }[]
  /** Published numbers PhotonVox doesn't compare with the carrier (a phone system taken over in place). Absent from an older server. */
  not_checked?: { number: string; site_id: string; location_id: string | null }[]
  requests: { id: string; status: string; items: { number: string; action: string }[]; reference: string; sent_at: string | null }[]
  /** How 911 leaves the phones now, per site (name empty) and per line with a 911 number of its own, in the order tried. Absent: no line has a second way out. */
  ways?: { site_id: string; name: string; ways: { carrier: string; number: string }[]; after_s: number }[]
}

/** Platform > 911, the second way out (GET /platform/911-ways). */
export interface SecondWay { carrier: string; carrier_label: string; number: string; leads: boolean }
export interface EmergencyLineRow {
  path: string; site: string; name: string; number: string; address: string | null; second: SecondWay | null; live: SecondWay | null; waiting: boolean
  problems: string[]; choices: { number: string; carrier: string; carrier_label: string; problem: string | null }[]
}
export interface EmergencyWaysOrganization {
  tenant_id: string; organization: string; published: boolean; held: boolean; first: { carrier: string; carrier_label: string }; after_s: number; lines: EmergencyLineRow[]
}
export interface EmergencyWays { carriers: { key: string; label: string; test: string | null; why_not: string | null }[]; organizations: EmergencyWaysOrganization[] }

export interface CarrierRequestRow {
  id: string
  organization: string
  carrier: string
  method: string
  status: 'open' | 'sent'
  items: { number: string; action: 'add' | 'change' | 'remove'; address: EmergencyAddress | null }[]
  reference: string
  created_at: string
  sent_at: string | null
  email: { subject: string; body: string }
}

export interface PendingLocation { id: string; organization: string; site_id: string; key: string; address: EmergencyAddress }

/** The voices greetings are spoken in (api/app/speech VOICES; decision 30: Google Chirp 3 HD), as integrators choose them. */
export const VOICES: [string, string][] = [
  ['en-US-Chirp3-HD-Kore', 'Kore (US English, female)'], ['en-US-Chirp3-HD-Charon', 'Charon (US English, male)'],
  ['en-US-Chirp3-HD-Aoede', 'Aoede (US English, female, lighter)'], ['es-US-Chirp3-HD-Kore', 'Kore (US Spanish, female)'],
]

/** The customer dashboard (GET /tenants/{id}/dashboard; api/app/dashboard.py). A part the engine could not give is null and named in `unavailable`. */
export type CallKind = 'inbound' | 'outbound' | 'internal'
export interface HourMix { inbound: number; outbound: number; internal: number }
export interface Dashboard {
  published: boolean
  as_of?: string
  timezone?: string
  site: string | null
  sites: { id: string; slug: string; name: string }[]
  unavailable?: ('history' | 'live' | 'voicemail')[]
  phone_system?: { status: PhoneSystemStatus; version: number }
  now?: { count: number; lines: number; calls: { kind: CallKind; who: { extension: string; name: string }[]; other: string | null; number: string | null; state: 'talking' | 'ringing'; seconds: number; site: string | null }[] } | null
  /** The Phones card, from what the monitor stored (api/app/monitor/pane.py), never from this request's live read. */
  phones?: PhonesCard | null
  /** The open problems at the person's sites, the most urgent first (the monitor's). */
  problems?: Trouble[]
  sources?: Sources
  // `told`: when Photon staff's email about outside calls went out (the words say "Photon was told at …" then, "Photon is checking." before)
  trunk?: { state: 'ok' | 'trouble' | 'unknown'; words: string; gateways: number; last_in: string | null; last_out: string | null; told?: string | null }
  today?: (HourMix & { calls: number; minutes: number; answered: number; missed: number; to_voicemail: number; by_hour: HourMix[]; peak_lines: number; in_progress?: number }) | null
  typical?: { days: number; weekday: string; by_hour: number[]; calls_so_far: number | null; minutes_so_far: number | null; missed_so_far: number | null } | null
  busiest?: { grid: number[][]; top: { weekday: number; hour: number; calls: number } | null } | null
  week?: HourMix | null
  emergency?: { at: string; dialed: string; extension: string | null; who: string | null; site: string | null; address: string | null; answered: boolean; seconds: number
    /** Only for a phone with a second way out: "second" when the first carrier did not take the call. */
    way?: 'first' | 'second' | null; hung_up?: boolean }[] | null
  voicemail?: { new: number; boxes: { box: string; extension: string | null; name: string; new: number; oldest_new: string | null }[] } | null
  numbers?: { number: string; site: string | null; rings: string; closed: string | null; calls_today: number; last_call: string | null }[]
}

// ---- the PhotonVox app: your lines, devices, links and pairing codes (docs/A1-PLAN.md §7, §8.3; api/app/routes/devices.py) ----
// As vox-api answers them (A1 P2, merged): every list is wrapped ({lines}, {people}, {devices}, {codes}; links are {users, people}), and a
// refusal is `{detail: {code, detail}}`, `code` one of the unions below. src/api/fixtures.ts holds an answer of each route, copied from the
// API's own tests, and src/api/devices.test.ts checks them and these types against api/app/routes/devices.py itself.

/** Why a device cannot use a line, or `ready` (app/devices.py line_state, in that order). */
export type LineState = 'ready' | 'not_published' | 'adopted' | 'no_credential' | 'no_gateway'

/** GET /tenants/{tid}/me/lines → `{lines, gateway}`: `gateway`, whether the organization's phone system offers the app at all, is told to a
 *  person with no line too.
 *
 *  One of your phone lines (`lines`, by user key), from the published version. Only lines at sites your access
 *  reaches are listed. A user no longer published has no extension, name or site (and `ring` is then `everywhere`). `device_url` is where a
 *  device connects, only while the line is `ready` (the instance's gateway; set-gateway always writes it). */
export interface Line {
  phone_system_id: string
  user: string
  extension: string | null
  name: string | null
  site_id: string | null
  ring: Ring
  state: LineState
  device_url?: string | null
}

/** POST /tenants/{tid}/me/devices: the body (routes/devices.py EnrollIn). `public_key` is the 91-byte uncompressed P-256 SPKI in base64url
 *  (the only form vox-api accepts); `model` and `label` at most 80 characters with no control characters or "<", ">"; `app_version` a
 *  version (APP_VERSION); `proof.t` whole Unix seconds within five minutes of vox-api's clock, `proof.sig` P1363 in base64url. */
export interface EnrollBody {
  user_key: string
  public_key: string
  key_alg: 'ES256'
  platform: DevicePlatform
  model: string
  app_version: string
  label: string
  proof: { t: number; sig: string }
  /** The version of the 911 notice the person confirmed (src/calling/notice911.ts); an older server ignores it. */
  emergency_notice?: string
}

/** PUT …/phone-system/users/{user}/link: the body (LinkIn). */
export interface LinkBody { person_id: string }

/** POST /tenants/{tid}/me/devices (EnrollIn) → 201: the device's id and where it connects. */
export interface Enrolled {
  device_id: string
  gateway_url: string
  line: { user: string; extension: string; name: string }
}

/** Why POST /tenants/{tid}/me/devices refused (routes/devices.py REFUSALS): 403 organization_suspended, not_linked, site_not_reached; 409
 *  the line's states, too_many_devices, key_in_use; 422 bad_proof, stale_proof. A body vox-api cannot read (a key that is not the 91-byte
 *  uncompressed P-256 SPKI, a published test key) is a 422 with FastAPI's list and no code; too many enrollments (20 an hour a person) a 429. */
export type EnrollRefusal =
  | 'organization_suspended' | 'not_linked' | 'site_not_reached'
  | Exclude<LineState, 'ready'> | 'too_many_devices' | 'key_in_use'
  | 'bad_proof' | 'stale_proof'

export type DevicePlatform = 'browser' | 'desktop' | 'ios' | 'android'

/** A device, as the people who may see it see it (routes/devices.py `_device`): never its key, only the key's first 8 hex digits.
 *  `revoked_reason` is '' while active. DELETE /tenants/{tid}/devices/{id} answers this (also for one already signed out, as it is). */
export interface AppDevice {
  id: string
  user: string
  site_id: string | null
  person_id: string | null
  enrolled_via: 'photonid' | 'pairing'
  platform: DevicePlatform
  model: string
  app_version: string
  label: string
  key_hint: string
  /** How the device is woken for a call: 'fcm' (an Android phone with a push token, never shown) or 'none' (A3, docs/A3-PUSH.md). */
  wake: 'none' | 'fcm'
  /** Since when the gateway cannot wake it by push, or null; and what the phone last said keeps it from ringing (null: it never said). Both absent
   *  from an older server. `components/RingHealth.tsx` has the words. */
  unwakeable_at?: string | null
  ring?: RingCheck | null
  push_updated_at: string | null
  created_at: string
  last_seen_at: string | null
  state: 'active' | 'signed_out'
  revoked_at: string | null
  revoked_reason: '' | 'signed_out' | 'revoked' | 'user_removed' | 'person_removed' | 'access_removed' | 'link_removed' | 'org_removed' | 'idle'
}

/** What a phone last said keeps it from ringing (its codes: contract/calling/v1 README `ring_check`; [] when nothing does), and when. */
export interface RingCheck { problems: string[]; checked_at: string }

/** One of your devices, in every organization, newest first (GET /me/devices → {devices}, signed-out ones too). Only devices enrolled with
 *  PhotonID are anyone's: a paired device has no person. `organization` is null once you no longer see the organization. */
export interface MyDevice extends AppDevice { tenant_id: string; organization: string | null }

/** A device of a user at the sites where you may enroll phones, active first, then newest (GET /tenants/{tid}/devices → {devices}).
 *  `person_name` is null for a paired device. */
export interface TeamDevice extends AppDevice { person_name: string | null }

/** DELETE /me/devices/{id} → 200, also for a device already signed out (its time then); 404 for a device that is not yours. */
export interface SignedOut { revoked_at: string }

/** A person who can be linked to a phone user: a direct member of the organization (D7). `email` is '' for someone invited without one. */
export interface LinkPerson { person_id: string; name: string; email: string }

/** A published user at your sites, ordered by extension, with its link (or the people whose email matches: suggestions, never links). */
export interface LinkRow {
  user: string
  name: string
  extension: string
  site_id: string
  email: string | null
  /** `name` and `email` are null when the linked person is gone from the directory's copy. */
  link: { person_id: string; name: string | null; email: string | null; linked_by: string; linked_at: string | null } | null
  suggested: LinkPerson[]
}

/** GET /tenants/{tid}/phone-system/links (404 `no_phone_system` without one). */
export interface Links { users: LinkRow[]; people: LinkPerson[] }

/** PUT …/phone-system/users/{user}/link `{person_id}` → 200 (the same person again changes nothing). */
export interface Linked { user: string; person_id: string; linked_by: string; linked_at: string | null }

/** DELETE …/phone-system/users/{user}/link → 200 (404 when there is no link): the line's devices signed out with it. */
export interface Unlinked { user: string; devices_signed_out: number }

/** Why a link was refused: 422 not_published (the user is not on the published phone system) or not_a_member (not a direct member, not
 *  active, or not someone the admin sees); 404 no_phone_system; 403 organization_suspended (only Photon staff change a suspended one). */
export type LinkRefusal = 'not_published' | 'not_a_member' | 'no_phone_system' | 'organization_suspended'

/** A pairing code waiting (GET …/phone-system/pairing-codes → {codes}, oldest first): its 2-character hint and expiry, never the code.
 *  DELETE …/phone-system/pairing-codes/{id} answers the code as it is then (also one already used, canceled or expired). */
export interface PairingCode {
  id: string
  user: string
  hint: string
  created_by: string
  created_at: string
  expires_at: string
  used_at: string | null
  canceled_at: string | null
}

/** POST …/phone-system/users/{user}/pairing-codes → 201: the code, shown once; `payload`, the web link (`<web origin>/pair#CODE`); and `app_link`, the
 *  link the PhotonVox app opens, drawn as a QR code: `photonvox://pair?c=<code>&a=<API origin>&g=<gateway URL>[&p=<pins>]` (docs/A3-ANDROID.md).
 *  `app_link` is missing only from an API older than A3's lane Q. `expires_in` is the seconds left by the server's clock: the countdown starts
 *  from it, because `expires_at` against this browser's clock is wrong by however far the admin's clock is off. */
export interface NewPairingCode { id: string; code: string; payload: string; app_link?: string; expires_at: string; expires_in?: number }

/** Why a code was refused: 403 organization_suspended (also for Photon staff); 409 the line's state (a code only for a line a device could
 *  use) or too_many_codes (50 waiting); 503 try_again; 404 outside your sites or no_phone_system; 429 after 30 in an hour. */
export type CodeRefusal = 'organization_suspended' | Exclude<LineState, 'ready'> | 'too_many_codes' | 'try_again' | 'no_phone_system'

/** The company's people on the published phone system at your sites, for transfers, by name (GET /tenants/{tid}/me/directory → {people}).
 *  Empty for someone with no line in the organization. */
export interface DirectoryEntry { user: string; name: string; extension: string; site_name: string }

// ---- phones (Step 4: api/app/routes/phones.py) ----

export interface PhoneSite { id: string; slug: string; name: string; ready: boolean; code: string; reason: string }
export interface PhoneUser {
  key: string; name: string; extension: string; has_phone: boolean
  /** The address a 911 call from this user's extension is registered at (the site's, or, for a user with a number of their own, that number's; empty when it cannot be told). */
  address?: string
  /** The user's own 911 number, when their extension shows one instead of the site's. */
  own_number?: string
  /** Why no phone can be added for this user: 'safety' (an elevator or alarm line), 'address_unknown' or 'leaving' (being removed with their phone). Empty when one can. */
  restricted?: string
}
/** GET /tenants/{id}/phones/setup: the sites this person may add phones at, each ready or not (and why), and the chosen site's users. */
export interface PhonesSetup {
  sites: PhoneSite[]; site: string | null; users: PhoneUser[]; next_extension: string | null
  /** The chosen site's validated 911 address, as one line (empty when it has none): where every phone added there must sit. */
  address?: string
  /** The phone system was taken over as it was (Hickory's): phones added here join its existing GDMS site and accounts. */
  taken_over?: boolean
  /** The makes of phone that can be added, when there is a choice (Yealink phones are switched on: docs/YEALINK.md). */
  vendors?: ('grandstream' | 'yealink')[]
}
/** One number on a paging speaker's allow list. */
export interface PagingEntry { number: string; name?: string }
/** GET/PUT /tenants/{id}/phones/{phone_id}/paging and POST .../paging/push: a paging speaker's allow list (the numbers that may page it; anyone else is blocked). */
export interface PagingList {
  /** False for a phone that has no allow list to manage from here. */
  supported: boolean
  allow: { number: string; name: string }[]
  /** The most numbers the speaker holds (150). */
  max?: number
  /** Whether this person may change the list now (they may, and the speaker is ready and PhotonVox is connected to GDMS). */
  can_edit?: boolean
  /** Why the list cannot be changed now, in a sentence, or null. */
  unavailable?: { code: string; detail: string } | null
  /** When the saved list was last sent to the speaker (ISO), or null. */
  pushed_at: string | null
  /** '' = not sent yet, 'pushed' = Grandstream accepted it, 'failed' = it was not sent (`detail` says why). */
  state: '' | 'pushed' | 'failed'
  detail: string
  /** The organization's people, to pick from (names are cut to what the list holds). `draft_only`: in the draft phone system, not live yet. */
  people: { name: string; extension: string; draft_only?: boolean }[]
  /** Numbers worth a quick add: door stations (and paging groups, when the API sends them). */
  suggest?: { number: string; name: string; kind: string }[]
}
export type PhoneState = 'enrolling' | 'ready' | 'failed' | 'removing' | 'removed'
/** A phone's live card: added (in GDMS), online (GDMS sees it), registered (the phone system sees it). */
export interface PhoneCard {
  id: string
  mac: string
  serial: string
  model: string
  site_id: string
  user: { key: string; name: string; extension: string } | null
  state: PhoneState
  /** Found in GDMS as it was set up (HUEPC's phones) and not taken over yet: shown, never changed or removed from here. */
  adopted?: boolean
  /** Taken over by Photon's conversion (the operator's `manage-phones`): PhotonVox's own phone from then on, changed, reset and removed like any other. */
  converted?: boolean
  /** Why the page offers no action on this phone: `safety` (a safety line that was there before PhotonVox: changed only by Photon staff, converted or not), `adopted` (not taken over yet), or '' (it can be changed). */
  locked?: '' | 'adopted' | 'safety'
  /** This phone's enrollment also added its user (their extension, voicemail box and GDMS account). */
  created_user?: boolean
  /** Whether Remove may take that user with the phone, and if not why (empty when there is nothing to say). */
  user_removable?: { ok: boolean; reason: string }
  steps: { added: boolean; online: boolean; registered: boolean }
  gdms: { status: string; account_status: string; firmware: string }
  error_code: string
  error: string
  created_at: string | null
  warnings: string[]
  /** Whose phone it is; absent for a Grandstream. `yealink`: what is known of a Yealink phone's settings. */
  vendor?: 'yealink'
  yealink?: YealinkFacts
  enrollment?: {
    state: string; kind?: 'add' | 'remove'; steps: string[]; waiting_for_publish: boolean; retrying: boolean; removal_stopped?: boolean
    /** What a removal came to (the API's own sentences): what happened to the phone's memory, and to the password it held. */
    result?: RemovalResult
    /** While a removal waits for GDMS to finish the phone's reset (the device is deleted only after it): when the reset was asked for, the longest the wait takes,
     *  whether the password is already changed (said only when it is true) and the last status GDMS showed. Null when it is not waiting. */
    progress?: RemovalProgress | null
  }
  /** What Remove will do to this phone, said before it is asked for (null for a phone that is not removable here). */
  removal?: RemovalEffects | null
}
/** `reset`: whether a factory reset is asked for; `password`: what becomes of the password the phone holds; `others`: the other live phones on its extension;
 *  `account`: `delete` when the extension's Grandstream account (the one PhotonVox made) is deleted along with the new password. */
export interface RemovalEffects {
  reset: boolean
  password: 'rotate' | 'shared' | 'original' | 'account_not_ours' | 'none' | 'user_removed' | 'adopted' | 'not_enrolled' | 'safety_user'
  others: number
  account?: 'delete' | ''
}
export interface RemovalProgress {
  stage: 'resetting'
  requested_at: string | null
  up_to_s: number
  password_changed: boolean
  task_status: number | null
  phone_online: boolean
}
export interface RemovalResult {
  reset?: { code: 'reset' | 'requested' | 'not_reset' | 'clears_itself' | 'never_here'; text: string }
  credential?: { code: string; text: string }
}
export type Assign = { kind: 'user'; user: string } | { kind: 'new'; name: string; extension?: string } | { kind: 'none' }

/** One resolved setting of a person or a default: what it is, and which level it comes from. */
export interface CallSetting { outcome: CallOutcome; source: 'user' | 'site' | 'organization' | 'site-unreachable'; path: string }
/** What a person or a default has with nothing set at its own level: what "Use the organization setting" stands for. */
export interface CallInherited { ring_seconds: number; ring_source: 'site' | 'organization' | null; no_answer: CallSetting | null }
/** One person's call settings, resolved (api/app/document/calls.py `document_view`, with the person's own fields around it). */
export interface CallPerson {
  name: string; extension: string; site: string; voicemail: boolean; own: CallRules | null
  ring_seconds: number; ring_source: 'user' | 'site' | 'organization' | null
  no_answer: CallSetting | null; busy: CallSetting | null; offline: CallSetting | null
  /** The ring time a phone system taken over in place already has on this extension (the Elevator's 120), when not set here: "The phone system has 120 s; not set here". */
  engine_ring_seconds: number | null
  sentence: { text: string; seconds: number; warning: string }
  /** A line named for what it is (the Elevator, an alarm): the site's and the organization's settings never apply to it. */
  safety: boolean
  inherited: CallInherited
}
/** The organization's or a site's default, said for someone with nothing of their own (`calls.layer_view`): who follows it, who has their own, which safety lines keep what they have. */
export interface CallLayer {
  sentence: { text: string; seconds: number; warning: string }
  ring_seconds: number; ring_source: 'user' | 'site' | 'organization' | null; no_answer: CallSetting | null
  inherited: CallInherited
  follow: string[]; own: string[]; keep: string[]
  /** For the organization: the sites that have a setting of their own. */
  sites: string[]
}
/** GET /phone-system/call-rules: the draft's call settings resolved for the page (docs/CALL-HANDLING-PLAN.md). */
export interface CallRulesView {
  organization: CallRules | null
  can_edit_organization: boolean
  organization_view: CallLayer
  sites: Record<string, CallRules | null>
  site_views: Record<string, CallLayer>
  users: Record<string, CallPerson>
  /** The phones the next publish would change, in words. */
  changes: { user: string; name: string; extension: string; before: string; after: string; set_by_hand: string[] }[]
}
/** POST /phone-system/call-rules/preview: what a setting would do before it is saved. `problems` stop publishing and are what this change would add; `notes` do not. */
export interface CallPreviewBody { scope: 'user' | 'site' | 'organization'; key?: string; call_rules: CallRules | null; voicemail?: boolean }
/** `replaces` (a default, on a phone system taken over in place): the phones whose hand-set ring time or forward the new default would write over, and what each has now. */
export interface CallPreview {
  problems: Problem[]; notes: Problem[]; view?: CallPerson; layer?: CallLayer
  replaces?: { user: string; name: string; extension: string; was: string }[]
}

// ---- Carriers: Telnyx numbers, 911 registration and the Upstreams page (docs/TELNYX.md; Photon staff only except CustomerNumber) ----

/** A number's 911 state with the carrier. `stale`: registered, but the site's 911 address changed afterwards. */
export type E911Status = 'none' | 'provisioning' | 'registered' | 'failed' | 'stale'
export interface E911Info { status: E911Status; detail: string; location_id: string | null; address_line: string | null; at: string | null }
/** A row of Photon's number stock. The carrier fields are absent on an API that only knows HTC numbers. */
export interface HeldNumber {
  number: string; tenant_id: string | null; organization: string | null; carrier: string; note: string
  state?: 'ordering' | 'active' | 'failed' | 'releasing' | 'porting'; state_detail?: string; provider?: 'telnyx' | null
  monthly_cents?: number | null; upfront_cents?: number | null; ordered_at?: string | null; e911?: E911Info | null
}
export interface CarrierStatus {
  provider: 'telnyx'; connected: boolean; gateway_key: string; connection_id: string | null; connection_name: string | null
  profile_id: string | null; profile_name: string | null; engine: { address: string; port: number } | null
  balance: { balance: string; available_credit: string; currency: string } | null
  /** Under this Photon staff are told (CARRIER_LOW_BALANCE); 0: never. */
  low_balance_cents: number; checked_at: string | null; last_error: string
  numbers: { active: number; ordering: number; e911_registered: number }; instances: { name: string; gateway_present: boolean }[]
}
export interface NumberSearchResult {
  number: string; type: 'local' | 'toll_free'; city: string; state: string; monthly_cents: number; upfront_cents: number; currency: string; e911_capable: boolean | null
}
export interface NumberSearch { results: NumberSearchResult[]; searched_at: string }
export interface OrderResult { number: string; state: 'active' | 'ordering' | 'failed' | 'releasing'; tenant_id: string | null; monthly_cents: number; upfront_cents: number; adopted: boolean }
export interface E911Location { id: string; site_name: string; key: string; address_line: string }
/** What an organization sees of its own numbers (never carrier ids or prices). */
export interface CustomerNumber {
  number: string; carrier?: string; carrier_label?: string
  e911?: { state: 'registered' | 'in_progress' | 'needs_attention' | 'not_set_up'; text: string } | null
}
