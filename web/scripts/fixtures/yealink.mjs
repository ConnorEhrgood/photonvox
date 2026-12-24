// Yealink phones on the Phones pages (docs/YEALINK.md), for scripts/screenshots.mjs, shaped as api/app/routes/yealink.py and phones.py answer.
export function yealinkFixtures() {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const ADDRESS = '1 Mill Road, Suite 200, Asheville, NC 28801'
  const users = [{ key: 'u-100', name: 'Front Desk', extension: '100', has_phone: false }, { key: 'u-101', name: 'Ada Front', extension: '101', has_phone: true },
    { key: 'u-102', name: 'Ben Office', extension: '102', has_phone: false }]
  const SETUP = { sites: [{ id: 's1', slug: 'cw-main', name: 'Main office', ready: true, code: '', reason: '' }], site: 's1', address: ADDRESS, taken_over: false, next_extension: '103',
    users, vendors: ['grandstream', 'yealink'] }
  const facts = (o) => ({ last_at: ago(60 * 9), firmware: '66.86.0.165', redirect: 'registered', redirect_words: 'Yealink’s redirect service sends this phone here when it is new, or after a factory reset.', note: '', ...o })
  const card = (o) => ({ id: 'y1', mac: '00:15:65:AB:CD:EF', serial: '1106312113402006', model: 'T46S', site_id: 's1', user: { key: 'u-101', name: 'Ada Front', extension: '101' }, state: 'ready',
    vendor: 'yealink', adopted: false, converted: false, locked: '', created_user: false, user_removable: { ok: false, reason: '' }, steps: { added: true, online: true, registered: true },
    gdms: { status: 'unknown', account_status: 'unknown', firmware: '' }, yealink: facts({}), error_code: '', error: '', created_at: ago(60 * 40), warnings: [],
    enrollment: { state: 'done', kind: 'add', steps: ['published', 'account', 'device'], waiting_for_publish: false, retrying: false }, ...o })
  const GRANDSTREAM = card({ id: 'g1', mac: '00:0B:82:ED:16:CF', serial: '34C04Y06FC', model: 'GRP2602', vendor: undefined, yealink: undefined, user: { key: 'u-100', name: 'Front Desk', extension: '100' },
    gdms: { status: 'online', account_status: 'normal', firmware: '1.0.5.68' } })
  const NEW = card({ id: 'y2', mac: '80:5E:C0:A1:B2:C3', serial: '803050E072200145', model: 'T48S', user: { key: 'u-102', name: 'Ben Office', extension: '102' }, steps: { added: true, online: false, registered: false },
    yealink: facts({ last_at: null, firmware: '', redirect: 'not_confirmed', redirect_words: 'It is not entered at Yealink’s redirect service, because nobody confirmed that it may be. Until then the phone has to be told its address.' }) })
  const STOCK = card({ id: 'y3', mac: '80:5E:C0:A1:B2:C4', serial: '803050E072200146', model: 'CP960', user: null, steps: { added: true, online: false, registered: false }, yealink: facts({ last_at: null, firmware: '' }) })
  const people = { 101: 'Ada Front', 102: 'Ben Office', 100: 'Front Desk' }
  const check = (body) => ({ ok: body.phones.every((p) => !p.extension || people[p.extension]), address: ADDRESS, rows: body.phones.map((p) => ({ ...p, name: people[p.extension] ?? '', was_here: p.mac === '00:15:65:AB:CD:EF',
    ok: !p.extension || !!people[p.extension], code: p.extension && !people[p.extension] ? 'no_user' : '',
    detail: p.extension && !people[p.extension] ? `Nobody in the published phone system has extension ${p.extension}.` : '', warnings: [] })) })
  const MOVE = { open: true, until: new Date(Date.now() + 7 * 864e5).toISOString(), networks: ['203.0.113.7'], phones: [
    { id: 'y1', mac: '00:15:65:AB:CD:EF', model: 'T46S', name: 'Ada Front', extension: '101', state: 'working' }, { id: 'y4', mac: '00:15:65:AB:CD:F0', model: 'T42S', name: 'Front Desk', extension: '100', state: 'told' },
    { id: 'y2', mac: '80:5E:C0:A1:B2:C3', model: 'T48S', name: 'Ben Office', extension: '102', state: 'waiting' }] }
  const home = { url: 'https://phones.vox.photonind.com/provision/yealink/v1/Yq3nT0c1XvB8mR2kLw9sZpHd7uJf4gAeQi6oNx5C/', username: 'kX2mQ9vTbL4nWc7e', password: 'r8YtPz3HsD6fGkJ1qVwN5xMbC0uEaL2o' }
  return {
    '/tenants/t1/phones/setup': [200, SETUP], '/tenants/t1/phones/setup?site_id=s1': [200, SETUP], '/tenants/t1/phones/setup?vendor=yealink': [200, SETUP], '/tenants/t1/phones/setup?site_id=s1&vendor=yealink': [200, SETUP],
    '/tenants/t1/phones': [200, [GRANDSTREAM, card({}), NEW, STOCK]], '/tenants/t1/phones/removed': [200, []], '/tenants/t1/phones/y2': [200, NEW], '/tenants/t1/phones/y1': [200, card({})],
    'POST /tenants/t1/yealink/phones': [202, check], '/tenants/t1/yealink/move?site_id=s1': [200, MOVE], 'POST /tenants/t1/yealink/move': [201, { ...MOVE, ...home }],
    'POST /tenants/t1/yealink/phones/y2/address': [200, { ...home, admin_password: 'Vb7Kq2ZtR9sLx4Wm' }],
  }
}
