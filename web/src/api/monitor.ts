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
