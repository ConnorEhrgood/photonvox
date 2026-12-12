// The Phones page's and an extension's fixtures for scripts/screenshots.mjs (docs/STEP5-PLAN.md §3.12, WP8), shaped as
// api/app/routes/extensions.py answers: GET /tenants/t1/phones/ext (every extension, worst first: Pat Pastor's desk phone unplugged, Ben
// Office's desk phone with the PhotonVox app beside it, the Annex's phone and door station, a lobby phone set to "not monitored" (gray,
// after the working ones), a conference room no phone has used yet),
// GET /tenants/t1/phones/ext?site=cw-annex, GET /tenants/t1/phones/ext/102 (Pat Pastor's page) and its Check now. Grandstream GDMS is not
// connected (Step 4 has no key yet), so Step 4's list is empty. Times are minutes before now.
export function phoneFixtures() {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const GDMS = { state: 'not_connected', tone: 'neutral', words: 'Not connected yet', since: null, phones: 0 }
  const SOURCES = { engine: { state: 'ok', since: null, as_of: ago(0.2) }, gdms: { state: 'not_connected', as_of: null } }
  const DESK = { class: 'desk', name: 'Grandstream GRP2602G' }
  const APP = { class: 'app', name: 'PhotonVox app' }
  const verdict = (o = {}) => ({ code: 'working', tone: 'good', whose: null, words: 'Working.', since: ago(4000), action: null, ...o })
  const engine = (devices = [DESK], words = 'Registered', registered = true) => ({ registered, words, devices })
  const row = (o) => ({ kind: 'user', site: 's1', site_name: 'Main office', state: 'working', monitored: true, expect: 'auto', listed: true,
    verdict: verdict(), engine: engine(), gdms: GDMS, ...o })
  const OFFLINE = 'Not connected: the phone, its network cable or its power. The PhotonVox app is still connected.'
  const pat = row({ id: 'e102', extension: '102', name: 'Pat Pastor', state: 'offline',
    verdict: verdict({ code: 'offline', tone: 'error', whose: 'phone', words: OFFLINE, since: ago(14) }),
    engine: engine([{ class: 'desk', name: 'Grandstream GRP2602G' }, APP], 'Not answering pings', false) })
  const ROWS = [
    pat,
    row({ id: 'e100', extension: '100', name: 'Ada Front' }),
    row({ id: 'e101', extension: '101', name: 'Ben Office', engine: engine([DESK, APP]) }),
    row({ id: 'e150', extension: '150', name: 'Side gate', kind: 'door', site: 's2', site_name: 'Annex', engine: engine([{ class: 'door', name: 'Grandstream GDS3710' }]) }),
    row({ id: 'e200', extension: '200', name: 'Cy Annex', site: 's2', site_name: 'Annex', engine: engine([{ class: 'desk', name: 'Yealink T54W' }]) }),
    row({ id: 'e120', extension: '120', name: 'Lobby courtesy phone', state: 'offline', monitored: false, expect: 'no',
      verdict: verdict({ code: 'offline', tone: 'neutral', whose: 'phone', words: 'Not connected: the phone, its network cable or its power.', since: ago(60 * 30) }),
      engine: engine([], 'No phone registered', false) }),
    row({ id: 'e110', extension: '110', name: 'Conference room', state: 'never_seen', monitored: false,
      verdict: verdict({ code: 'no_phone', tone: 'neutral', words: 'No phone has connected to this extension yet.', since: null }),
      engine: engine([], 'No phone registered', false) }),
  ]
  const summary = (o = {}) => ({ state: 'ok', words: null, since: null, as_of: ago(0.2), online: 4, offline: 1, total: 5, unknown: 0, no_phone: 1, app_only: 0,
    not_monitored: 1, apps: 2, checking: null, unverified_words: null, ...o })
  const SITES = [{ id: 's2', slug: 'cw-annex', name: 'Annex' }, { id: 's1', slug: 'cw-main', name: 'Main office' }]
  const LIST = { published: true, site: null, sites: SITES, timezone: 'America/New_York', summary: summary(), sources: SOURCES, rows: ROWS }
  const ANNEX = { ...LIST, site: 's2', summary: summary({ online: 2, offline: 0, total: 2, no_phone: 0, not_monitored: 0, apps: 0 }), rows: ROWS.filter((r) => r.site === 's2') }
  const action = (key, label, available = true, why = null) => ({ key, label, available, why })
  const GDMS_WHY = "Not available yet: PhotonVox can't reboot, re-provision or reset a phone through Grandstream GDMS."
  const device = (o) => ({ class: 'desk', name: 'Grandstream GRP2602G', vendor: 'Grandstream', model: 'GRP2602G', firmware: '1.0.5.15', profile: 'internal',
    ping: 'Not answering pings', expires_s: 240, ...o })
  const { site: _site, expect: _expect, ...base } = pat
  const DETAIL = {
    ...base, published: true, site: { id: 's1', slug: 'cw-main', name: 'Main office', timezone: 'America/New_York' },
    expect: { value: 'auto', set_by: null, set_at: null, monitored: true, words: 'Monitored, since a phone has connected to it.', choices: ['auto', 'yes', 'no'] },
    reason: 'unreachable', state_since: ago(14), first_seen_at: ago(60 * 24 * 12), last_seen_at: ago(14),
    devices: [device()],
    app_devices: [device({ class: 'app', name: 'PhotonVox app', vendor: 'PhotonVox', model: 'app', firmware: '0.4.0', profile: 'apps',
      ping: 'Registered (this engine doesn’t ping it)', expires_s: 3300 })],
    phones: [],
    actions: [action('check', 'Check now'), action('expect', 'Monitor this extension'), action('acknowledge', 'Acknowledge the problem'),
      action('unreachable', 'Where calls go while this phone is offline'), action('reboot', 'Reboot', false, GDMS_WHY),
      action('reprovision', 'Re-provision', false, GDMS_WHY), action('factory_reset', 'Factory reset', false, GDMS_WHY),
      action('move', 'Move to another user', false, "Not available yet: moving a phone to another user isn't built.")],
    problems: [{ id: 'p1', kind: 'phone_offline', severity: 'error', whose: 'phone', words: 'Pat Pastor (102) is offline: the phone, its cable or its power.',
      since: ago(14), site: 's1', site_name: 'Main office', cleared_at: null, meanwhile: 'Meanwhile, calls to this phone ring the PhotonVox app, then go to voicemail.',
      acknowledged: null, actions: ['acknowledge', 'snooze'], snoozed_until: null }],
    events: [{ at: ago(14), from: 'working', to: 'offline', words: 'Offline: not answering pings' },
      { at: ago(60 * 26), from: 'unknown', to: 'working', words: 'Working' },
      { at: ago(60 * 26 + 3), from: 'working', to: 'unknown', words: 'Being checked: the phone engine is reconnecting phones' },
      { at: ago(60 * 24 * 12), from: 'never_seen', to: 'working', words: 'Working' }],
    offline_calls: { setting: 'voicemail', voicemail: true, words: 'While this phone is offline, calls to it ring the PhotonVox app, then go to voicemail.' },
    sources: SOURCES, as_of: ago(0.2),
  }
  const CHECK = { at: ago(0), ok: true, registered: false, state: 'unreachable', error: null,
    words: 'Registered, but not answering pings now: the phone, its network cable or its power. The PhotonVox app is connected too.',
    devices: [device(), DETAIL.app_devices[0]] }
  return {
    '/tenants/t1/phones/ext': [200, LIST], '/tenants/t1/phones/ext?site=cw-annex': [200, ANNEX],
    '/tenants/t1/phones/ext/102': [200, DETAIL], '/tenants/t1/phones/ext/102/check': [200, CHECK], '/tenants/t1/phones': [200, []],
  }
}
