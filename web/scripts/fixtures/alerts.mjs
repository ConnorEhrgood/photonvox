// Settings → Alerts' fixtures for scripts/screenshots.mjs (docs/STEP5-PLAN.md §3.7, WP7), shaped as api/app/routes/alerts.py answers:
// GET /tenants/t1/alert-settings (the alerts on trial: the shadow week, two sites, one with the per-phone alert and a snooze) and
// GET /tenants/t1/alerts (the last week's problems with what was emailed of each, and the recent email). Times are minutes before now.
export function alertFixtures() {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const site = (o) => ({ id: 's1', name: 'Main office', timezone: 'America/New_York', has_hours: true, can_change: true, confirm_min: 5, phone_offline_min: null,
    open_hours_only: false, snoozed_until: null, ...o })
  const SETTINGS = {
    mode: 'staff', staff_address_set: true, extra_emails: ['frontdesk@cedarworks.example'], can_change_extra: true, mail_me: true,
    sites: [site({ id: 's2', name: 'Annex', phone_offline_min: 30, open_hours_only: true, snoozed_until: ago(-180) }), site()],
    who: { source: 'partner', people: 2, extra: 1 },
    ranges: { confirm_min: [1, 15], phone_offline_min: [5, 1440], extra_emails: 5, snooze_days: 7 },
  }
  const notice = (status, to, at, reason = null) => ({ status, reason, to, at })
  const problem = (o) => ({ id: 'r1', kind: 'site_offline', words: 'Main office lost its connection: all 4 phones went offline together. Usually the site\'s internet or power.',
    site: 's1', site_name: 'Main office', since: ago(26), cleared_at: null, closed_at: null, close_reason: null, acknowledged: true,
    start: notice('sent', 2, ago(21)), recovery: null, ...o })
  const RECENT = {
    mode: 'staff',
    problems: [problem(),
      problem({ id: 'r2', kind: 'phone_offline', words: 'Cy Annex (200) is offline: the phone, its cable or its power.', site: 's2', site_name: 'Annex', since: ago(1500),
        cleared_at: ago(1440), closed_at: ago(1435), close_reason: 'recovered', acknowledged: false,
        start: notice('skipped', 0, ago(1470), 'Shadow week (MONITOR_ALERTS=staff): a copy went to Photon staff instead.'), recovery: null }),
      problem({ id: 'r3', kind: 'site_offline', words: 'Annex lost its connection: all 2 phones went offline together. Usually the site\'s internet or power.',
        site: 's2', site_name: 'Annex', since: ago(4000), cleared_at: ago(3999), closed_at: ago(3994), close_reason: 'recovered', acknowledged: false, start: null })],
    mails: [
      { id: 'm1', event: 'start', subject: 'PhotonVox: Cedar Works: a site\'s phones are offline', status: 'sent', reason: null, to: 'Partner support', created_at: ago(21), sent_at: ago(21) },
      { id: 'm2', event: 'start', subject: 'PhotonVox: Cedar Works: a site\'s phones are offline', status: 'skipped', to: 'frontdesk@cedarworks.example',
        reason: 'Held back: this address\'s ceiling (6 an hour, 20 a day).', created_at: ago(21), sent_at: null },
      { id: 'm3', event: 'start', subject: 'PhotonVox: Cedar Works: a phone is offline', status: 'skipped', to: 'Partner support',
        reason: 'Shadow week (MONITOR_ALERTS=staff): a copy went to Photon staff instead.', created_at: ago(1470), sent_at: null }],
  }
  return { '/tenants/t1/alert-settings': [200, SETTINGS], '/tenants/t1/alerts': [200, RECENT] }
}
