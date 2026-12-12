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

/** The Dashboard's Phones card. `no_phone`: extensions no phone has used yet (not offline; `app_only` of them use only the PhotonVox app).
 *  `apps`: the PhotonVox app's registrations, never counted as a phone online. */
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
}

/** Where the pane's phone status comes from: the engine (through the monitor) and, from Step 4, Grandstream's GDMS. */
export interface Sources {
  engine: { state: MonitorView; since: string | null; as_of: string | null }
  gdms: { state: 'not_connected' | 'ok' | 'stale' | 'unavailable'; as_of: string | null }
}

/** GET /tenants/{id}/problems: the nav badge's count, and the problems. */
export interface Troubles {
  problems: Trouble[]
  open: number
}
