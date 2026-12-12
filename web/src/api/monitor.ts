// The monitoring pane's types (docs/STEP5-PLAN.md §3.12), as vox-api answers them from what the monitor stored (api/app/monitor/pane.py).
// `Problem` is taken by the document's validation (types.ts), so a monitoring problem is a `Trouble`.

/** Whether the monitor's snapshot can be shown: `ok`; `none` (it has not read this phone system yet); `stale` (it stopped reading it);
 *  `engine_down` (Photon's phone engine reports itself broken); `blind` (PhotonVox can't read this phone system). Only `ok` shows phones
 *  online or offline: the others say so in one sentence, and the counts are null (not known), never 0. */
export type MonitorView = 'ok' | 'none' | 'stale' | 'engine_down' | 'blind'
/** The state the rules gave a site (rules.SITE_STATES). */
export type SiteState = 'none' | 'unknown' | 'outage' | 'phone_or_site' | 'some_offline' | 'ok'
/** /v1/summary's state words (the suite's contract). */
export type LineState = 'ok' | 'attention' | 'down' | 'unknown'
export type Tone = 'good' | 'info' | 'neutral' | 'warning' | 'error'
export type Whose = 'phone' | 'site' | 'photon' | 'carrier' | 'config'

/** One phone (a user's extension or a door station) that is offline, with the rules' words for it (rules.phone_verdict). `folded`: it went
 *  offline with its site, whose one sentence tells it. */
export interface PhoneRow {
  id: string
  extension: string
  name: string
  kind: 'user' | 'door'
  site: string
  since: string | null
  verdict: string
  tone: Tone
  whose: Whose | null
  words: string
  folded: boolean
}

/** One site's phones on the card. `words`: its outage's sentence while it has one, else a few words. */
export interface SiteStatus {
  id: string
  name: string
  state: SiteState
  outage: boolean
  online: number | null
  offline: number | null
  unknown: number | null
  total: number
  since: string | null
  words: string
  summary: LineState
  short: string
}

/** Why phones read unknown (being checked), in the rules' words: `restarted` within the grace after FreeSWITCH restarted ("The phone
 *  engine restarted; phones are reconnecting."), `engine` the engine reconnecting phones, `held` PhotonVox checking whether the site or the
 *  engine is the cause, `stale` a missing read, `blind` PhotonVox unable to see. Never offline, never counted as down. */
export interface Checking {
  reason: 'restarted' | 'engine' | 'held' | 'stale' | 'blind'
  words: string
  since: string | null
}

/** The Dashboard's Phones card. `no_phone`: extensions no phone has used yet (not offline; `app_only` of them use only the PhotonVox app).
 *  `apps`: the PhotonVox app's registrations, never counted as a phone online. `unverified`: phones online on a profile that does not ping
 *  (a pulled cable shows only when the registration expires: `unverified_words`). */
export interface PhonesCard {
  state: MonitorView
  words: string | null
  since: string | null
  as_of: string | null
  stale: boolean
  online: number | null
  total: number
  unknown: number | null
  offline: PhoneRow[]
  no_phone: number
  app_only: number
  not_monitored: number
  devices: number | null
  apps: number
  sites: SiteStatus[]
  checking: Checking | null
  unverified: number | null
  unverified_words: string | null
}

/** An open problem (the rules' words), the most urgent first. `cleared_at`: back to normal, closing after its hold. `meanwhile`: what
 *  callers get while the phones are offline. */
export interface Trouble {
  id: string
  kind: string
  severity: 'error' | 'warning'
  whose: Whose
  words: string
  since: string | null
  site: string | null
  site_name: string | null
  cleared_at: string | null
  meanwhile: string | null
  acknowledged: { at: string | null; by: string | null; note: string | null } | null
  /** What this person may do about it (the server decides; the web shows only these): acknowledge (with a note), withdraw an
   *  acknowledgement, snooze its site's alerts. Absent from answers before alerts (WP7). */
  actions?: TroubleAction[]
  /** Its site's alerts are snoozed until then (email to the organization's contacts is held; Photon's and 911's never). */
  snoozed_until?: string | null
}

export type TroubleAction = 'acknowledge' | 'withdraw' | 'snooze'

// ---- alerts (docs/STEP5-PLAN.md §3.7, WP7: api/app/routes/alerts.py) ----

/** MONITOR_ALERTS on the server: `off` records what would be sent and sends nothing; `staff` sends everything to Photon staff only (the
 *  shadow week); `on` sends. */
export type AlertMode = 'off' | 'staff' | 'on'

/** One site's alert settings. `phone_offline_min` null: the per-phone alert is off (the default). `has_hours`: the site has open hours in
 *  the phone system, so "open hours only" means something. */
export interface AlertSite {
  id: string
  name: string
  timezone: string
  has_hours: boolean
  can_change: boolean
  confirm_min: number
  phone_offline_min: number | null
  open_hours_only: boolean
  snoozed_until: string | null
}

/** GET /tenants/{id}/alert-settings. `extra_emails` is null for a person limited to some sites; `who` is who the organization's alerts go
 *  to now: its partner's contacts, else its own owners and admins, plus the extra addresses. */
export interface AlertSettings {
  mode: AlertMode
  sites: AlertSite[]
  staff_address_set: boolean
  extra_emails: string[] | null
  can_change_extra: boolean
  mail_me: boolean
  who: { source: 'partner' | 'organization' | 'extra' | 'none'; people: number; extra: number }
  ranges: { confirm_min: [number, number]; phone_offline_min: [number, number]; extra_emails: number; snooze_days: number }
}

/** What was emailed of one problem's start or end to the organization's contacts: the best status, why when it was not sent, to how many. */
export interface Notice {
  status: 'sent' | 'queued' | 'skipped' | 'failed'
  reason: string | null
  to: number
  at: string | null
}

export interface RecentProblem {
  id: string
  kind: string
  words: string
  site: string | null
  site_name: string | null
  since: string | null
  cleared_at: string | null
  closed_at: string | null
  close_reason: string | null
  acknowledged: boolean
  start: Notice | null
  recovery: Notice | null
}

export interface RecentMail {
  id: string
  event: 'start' | 'recovery' | 'digest'
  subject: string
  status: Notice['status']
  reason: string | null
  to: string | null
  created_at: string | null
  sent_at: string | null
}

/** GET /tenants/{id}/alerts: the last week's problems with what was emailed of each, and the organization's recent email. */
export interface RecentAlerts {
  mode: AlertMode
  problems: RecentProblem[]
  mails: RecentMail[]
}

/** Where the pane's phone status comes from: the engine (through the monitor) and, from Step 4, Grandstream's GDMS (`connected`: Photon's
 *  GDMS account is, but the monitor does not read it yet; each phone's GDMS status is on the Phones page). */
export interface Sources {
  engine: { state: MonitorView; since: string | null; as_of: string | null }
  gdms: { state: 'not_connected' | 'connected' | 'ok' | 'stale' | 'unavailable'; as_of: string | null }
}

/** GET /tenants/{id}/dashboard/phones?site=: the Phones card, the problems and the sources alone, from the monitor's snapshot (never the
 *  engine): a site home's status card. */
export interface PhonesStatus {
  published: boolean
  site: string | null
  timezone?: string
  phones?: PhonesCard | null
  problems?: Trouble[]
  sources?: Sources
}

/** GET /tenants/{id}/problems: the nav badge's count, and the problems. */
export interface Troubles {
  problems: Trouble[]
  open: number
}

// ---- the extension and phone level (docs/STEP5-PLAN.md §3.12, WP8: api/app/routes/extensions.py, api/app/monitor/phone_level.py) ----

/** A phone's verdict (rules.VERDICTS): the engine's and, where Photon's GDMS account is connected, Grandstream's together. */
export type VerdictCode = 'working' | 'unknown' | 'no_phone' | 'app_only' | 'offline' | 'site_offline' | 'config_problem' | 'removed'

/** The rules' verdict for one extension, with its words and since when. `action`: what would fix it (re-provision a setup problem). */
export interface Verdict {
  code: VerdictCode
  tone: Tone
  whose: Whose | null
  words: string
  since: string | null
  action: string | null
}

/** A device's class (classify.CLASSES): a desk phone, a door station, a softphone, the PhotonVox app, or one no table recognizes. A class
 *  this web does not know yet gets a generic row. */
export type DeviceClass = 'desk' | 'door' | 'soft' | 'app' | 'unknown'

/** A device as the Phones page lists it. */
export interface DeviceBrief {
  class: DeviceClass | string
  name: string
}

/** A device on an extension's page: never an address; the User-Agent only for one no table recognizes. `ping`: whether it answers
 *  FreeSWITCH's pings in words; `expires_s`: when it must register again, at the monitor's last read. */
export interface DeviceDetail extends DeviceBrief {
  vendor: string | null
  model: string | null
  firmware: string | null
  profile: string | null
  ping: string | null
  expires_s: number | null
  ua?: string
}

/** The phone system's view of an extension: registered (null: not known now), in words, with the devices it lists. */
export interface EngineColumn {
  registered: boolean | null
  words: string | null
  devices: DeviceBrief[]
}

/** Grandstream's view of an extension, from Step 4's phones on it: "Not connected yet" (neutral) until Photon's GDMS account is. */
export type GdmsState = 'not_connected' | 'no_phone' | 'adding' | 'removing' | 'failed' | 'online' | 'abnormal' | 'offline' | 'missing' | 'unknown' | 'earlier' | 'stale'
export interface GdmsColumn {
  state: GdmsState
  tone: Tone
  words: string
  since: string | null
  phones: number
}

/** One extension on the Phones page (a user's or a door station's), worst first. `listed` false: the monitor has not read it yet. */
export interface ExtensionRow {
  id: string
  extension: string
  name: string
  kind: 'user' | 'door'
  site: string
  site_name: string | null
  state: string | null
  monitored: boolean
  expect: Expect
  listed: boolean
  verdict: Verdict
  engine: EngineColumn
  gdms: GdmsColumn
}

/** The Phones page's line: the Dashboard's card's counts (null while the status can't be shown). */
export interface ExtensionSummary {
  state: MonitorView
  words: string | null
  since: string | null
  as_of: string | null
  online: number | null
  offline: number | null
  total: number
  unknown: number | null
  no_phone: number
  app_only: number
  not_monitored: number
  apps: number
  checking: Checking | null
  unverified_words: string | null
}

/** GET /tenants/{id}/phones/ext?site= */
export interface ExtensionList {
  published: boolean
  site: string | null
  sites: { id: string; slug: string; name: string }[]
  timezone?: string
  summary?: ExtensionSummary
  sources?: Sources
  rows?: ExtensionRow[]
}

/** auto: monitored once a phone has connected; yes: expected (monitored before one does); no: not monitored. */
export type Expect = 'auto' | 'yes' | 'no'

/** One of Step 4's phones on the extension, with GDMS's status in words. */
export interface ExtensionPhone {
  id: string
  mac: string
  model: string
  state: string
  status: string
  firmware: string | null
  checked_at: string | null
  adopted: boolean
  error: string | null
  words: string
  tone: Tone
}

/** What may be done on an extension (rules.actions_for): only what the person's role allows; one that needs what is not built yet is
 *  listed with `available` false and why. */
export interface PhoneAction {
  key: string
  label: string
  available: boolean
  why: string | null
}

/** One state change, in words. */
export interface StatusChange {
  at: string
  from: string | null
  to: string
  words: string
}

/** GET /tenants/{id}/phones/ext/{extension}: the row, with its site and expectation in full. */
export interface ExtensionDetail extends Omit<ExtensionRow, 'site' | 'expect'> {
  published: boolean
  site: { id: string; slug: string; name: string; timezone: string }
  expect: Expectation
  reason: string | null
  state_since: string | null
  first_seen_at: string | null
  last_seen_at: string | null
  devices: DeviceDetail[]
  app_devices: DeviceDetail[]
  phones: ExtensionPhone[]
  actions: PhoneAction[]
  problems: Trouble[]
  events: StatusChange[]
  offline_calls: { setting: 'voicemail' | 'none'; voicemail: boolean; words: string } | null
  sources: Sources
  as_of: string | null
}

/** POST …/check: what the engine says of the extension now (nothing is stored; the page follows at the monitor's next read). */
export interface CheckResult {
  at: string
  ok: boolean
  registered: boolean | null
  state: 'up' | 'up_unverified' | 'unreachable' | 'absent' | null
  words: string
  error: string | null
  devices: DeviceDetail[]
}

/** The expectation of an extension, in words, with who set it. */
export interface Expectation {
  value: Expect
  set_by: string | null
  set_at: string | null
  monitored: boolean
  words: string
  choices: Expect[]
}
