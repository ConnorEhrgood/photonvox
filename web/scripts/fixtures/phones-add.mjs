// The add-phone flow and the phones list on a phone system taken over in place (Hickory Church's shape), for scripts/screenshots.mjs, shaped as
// api/app/routes/phones.py answers: GET /tenants/t1/phones/setup (the chosen site's address, users, next extension), POST /tenants/t1/phones
// (a card), GET /tenants/t1/phones (cards: adopted desk phones read only, a second phone for the pastor, and a new user's phone that Remove can
// take the user with). Times are minutes before now.
export function phonesAddFixtures() {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const SETUP = {
    sites: [{ id: 's1', slug: 'cw-main', name: 'Main office', ready: true, code: '', reason: '' },
      { id: 's2', slug: 'cw-annex', name: 'Annex', ready: false, code: 'no_emergency_address', reason: 'This site has no validated emergency (911) address yet. Phones can be added once Photon has validated it.' }],
    site: 's1', address: '1 Mill Road, Suite 200, Asheville, NC 28801', taken_over: true, next_extension: '103',
    users: [{ key: 'u-100', name: 'Main Office', extension: '100', has_phone: true }, { key: 'u-101', name: 'Pastor', extension: '101', has_phone: true },
      { key: 'u-102', name: 'Office Direct', extension: '102', has_phone: false }, { key: 'u-701', name: 'Elevator', extension: '701', has_phone: true }],
  }
  const card = (o) => ({ id: 'p', mac: '00:0B:82:00:01:00', serial: '20EYZK0JA0000100', model: 'GRP2602', site_id: 's1', user: { key: 'u-100', name: 'Main Office', extension: '100' },
    state: 'ready', adopted: true, created_user: false, user_removable: { ok: false, reason: '' }, steps: { added: true, online: true, registered: true },
    gdms: { status: 'online', account_status: 'normal', firmware: '1.0.5.68' }, error_code: '', error: '', created_at: ago(60 * 20), warnings: [],
    enrollment: { state: 'done', kind: 'add', steps: [], waiting_for_publish: false, retrying: false }, ...o })
  const VISITOR = { key: 'u-visiting-speaker', name: 'Visiting Speaker', extension: '103' }
  const NEW = card({ id: 'pn', mac: '00:0B:82:ED:16:CF', serial: '20EYZK0JA0ED16CF', adopted: false, user: VISITOR, created_user: true, created_at: ago(2),
    user_removable: { ok: true, reason: '' }, steps: { added: true, online: true, registered: false } })
  const PHONES = [NEW, card({ id: 'p1', mac: '00:0B:82:00:01:00' }),
    card({ id: 'p2', mac: '00:0B:82:00:01:01', user: { key: 'u-101', name: 'Pastor', extension: '101' } }),
    card({ id: 'p3', mac: '00:0B:82:00:07:01', model: 'HT801', user: { key: 'u-701', name: 'Elevator', extension: '701' } }),
    card({ id: 'p4', mac: '00:0B:82:A1:B2:C3', adopted: false, user: { key: 'u-101', name: 'Pastor', extension: '101' }, created_at: ago(5),
      steps: { added: true, online: true, registered: true } })]
  return {
    '/tenants/t1/phones/setup': [200, SETUP], '/tenants/t1/phones/setup?site_id=s1': [200, SETUP], 'POST /tenants/t1/phones': [202, NEW],
    '/tenants/t1/phones/pn': [200, NEW], 'LIST': [200, PHONES],
  }
}
