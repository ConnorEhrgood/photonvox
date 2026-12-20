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
    state: 'ready', adopted: true, converted: false, locked: 'adopted', created_user: false, user_removable: { ok: false, reason: '' }, steps: { added: true, online: true, registered: true },
    gdms: { status: 'online', account_status: 'normal', firmware: '1.0.5.68' }, error_code: '', error: '', created_at: ago(60 * 20), warnings: [],
    enrollment: { state: 'done', kind: 'add', steps: [], waiting_for_publish: false, retrying: false }, ...o })
  const VISITOR = { key: 'u-visiting-speaker', name: 'Visiting Speaker', extension: '103' }
  const NEW = card({ id: 'pn', mac: '00:0B:82:ED:16:CF', serial: '20EYZK0JA0ED16CF', adopted: false, locked: '', user: VISITOR, created_user: true, created_at: ago(2),
    user_removable: { ok: true, reason: '' }, steps: { added: true, online: true, registered: false } })
  const PHONES = [NEW, card({ id: 'p1', mac: '00:0B:82:00:01:00' }),
    card({ id: 'p2', mac: '00:0B:82:00:01:01', user: { key: 'u-101', name: 'Pastor', extension: '101' } }),
    card({ id: 'p3', mac: '00:0B:82:00:07:01', model: 'HT801', locked: 'safety', user: { key: 'u-701', name: 'Elevator', extension: '701' } }),
    card({ id: 'p4', mac: '00:0B:82:A1:B2:C3', adopted: false, locked: '', user: { key: 'u-101', name: 'Pastor', extension: '101' }, created_at: ago(5),
      steps: { added: true, online: true, registered: true } })]
  return {
    '/tenants/t1/phones/setup': [200, SETUP], '/tenants/t1/phones/setup?site_id=s1': [200, SETUP], 'POST /tenants/t1/phones': [202, NEW],
    '/tenants/t1/phones/pn': [200, NEW], 'LIST': [200, PHONES], '/tenants/t1/phones/removed': [200, []],
  }
}

// A removal as it goes (phones.py's DELETE, then GET /phones/{id} until the phone is removed, with the outcome the API's own sentences give): the list before and after, the
// card read while it is "removing", and then removed with `enrollment.result`. `how` is one of `reset` (a new user's phone, online: reset, the extension goes), `offline` (a second phone
// on a hand-built extension, unplugged: reset requested, password kept because the extension was there before PhotonVox) or `stopped` (the engine did not answer: Removal stopped).
// Each call makes a table of its own, so the state it keeps starts again for each screenshot size.
export function phonesRemoveFixtures(how) {
  const base = phonesAddFixtures()
  const phones = base.LIST[1].map((p) => ({ ...p }))
  const target = how === 'reset' ? 'pn' : 'p4'
  const row = phones.find((p) => p.id === target)
  row.removal = how === 'reset' ? { reset: true, password: 'rotate', others: 0 } : { reset: true, password: 'original', others: 1 }
  if (how === 'offline') row.gdms = { status: 'offline', account_status: 'none', firmware: '1.0.5.68' }
  const outcome = {
    reset: { reset: { code: 'reset', text: 'The phone was reset (GDMS confirmed).' }, credential: { code: 'user_removed', text: 'Its password no longer works: the user’s extension was removed.' } },
    offline: { reset: { code: 'requested', text: 'The phone was offline when the reset was asked for. GDMS did not confirm the reset (status 4). Reset it by hand before it goes anywhere else.' },
      credential: { code: 'original', text: 'This extension was there before PhotonVox managed the phone system, so its password was not changed. The removed phone may still hold the password.' } },
  }[how]
  const enrollment = (o) => ({ state: 'done', kind: 'remove', steps: [], waiting_for_publish: false, retrying: false, ...o })
  let asked = 0
  return {
    ...base,
    'LIST': undefined,
    [`DELETE /tenants/t1/phones/${target}`]: [202, () => { asked = 1; return { ...row, state: 'removing' } }],
    '/tenants/t1/phones': [200, () => (asked && how !== 'stopped' ? phones.filter((p) => p.id !== target)
      : asked ? phones.map((p) => (p.id === target ? { ...p, state: 'ready', error: 'Removal stopped: The phone system’s engine did not answer while the password was being changed. Remove it again to finish.',
        enrollment: enrollment({ state: 'failed', steps: ['reset_requested'], removal_stopped: true }) } : p)) : phones)],
    // The last day's removals (GET /phones/removed): the one just asked for, once it has finished.
    '/tenants/t1/phones/removed': [200, () => (asked && how !== 'stopped' ? [{ ...row, state: 'removed', enrollment: enrollment({ steps: ['reset_requested', 'credential_done', 'reset_checked', 'device_deleted'], result: outcome }) }] : [])],
    [`/tenants/t1/phones/${target}`]: [200, () => (how === 'stopped' ? { ...row, state: 'ready', error: 'Removal stopped: The phone system’s engine did not answer while the password was being changed. Remove it again to finish.',
        enrollment: enrollment({ state: 'failed', steps: ['reset_requested'], removal_stopped: true }) }
        : { ...row, state: 'removed', enrollment: enrollment({ steps: ['reset_requested', 'credential_done', 'reset_checked', 'device_deleted'], result: outcome }) })],
  }
}

// A removal in the middle of the wait for the reset (the device stays in GDMS until it ends): the new user's phone is `removing`, the card says so with the time so far, and says the
// password is already changed once `credential_done`. `how` is `resetting` (changed) or `waiting` (the user's publish first: the plain word).
export function phonesRemovingFixtures(how = 'resetting') {
  const base = phonesAddFixtures()
  const asked = new Date(Date.now() - 135e3).toISOString()
  const phones = base.LIST[1].map((p) => (p.id === 'pn' ? { ...p, state: 'removing', removal: null,
    enrollment: { state: 'queued', kind: 'remove', steps: how === 'resetting' ? ['reset_requested', 'user_unpublished', 'credential_done'] : [], waiting_for_publish: false, retrying: false,
      result: {}, progress: how === 'resetting' ? { stage: 'resetting', requested_at: asked, up_to_s: 300, password_changed: true, task_status: 2, phone_online: true } : null } } : p))
  return { ...base, 'LIST': undefined, '/tenants/t1/phones': [200, phones] }
}

// Hickory after Photon converted one desk phone (hickory/normal-tenant; the operator's `manage-phones`): the Pastor's phone is still adopted (not taken over yet), the Main Office
// phone is converted (a normal phone: Remove resets it and changes the extension's password), and the elevator's adapter is a safety line Photon staff change, converted or not.
// `GET /phones` answers as phones.py does: `adopted`, `converted`, `locked` ('', 'adopted' or 'safety') and `removal` (what Remove will do; null where it is refused).
export function phonesConvertedFixtures() {
  const base = phonesAddFixtures()
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const card = (o) => ({ ...base.LIST[1][1], ...o })
  const phones = [
    card({ id: 'p1', mac: '00:0B:82:00:01:00', adopted: false, converted: true, locked: '', created_at: ago(60 * 20), removal: { reset: true, password: 'rotate', others: 0, account: 'delete' } }),
    card({ id: 'p2', mac: '00:0B:82:00:01:01', user: { key: 'u-101', name: 'Pastor', extension: '101' } }),
    card({ id: 'p3', mac: '00:0B:82:00:07:01', model: 'HT801', locked: 'safety', user: { key: 'u-701', name: 'Elevator', extension: '701' } })]
  return { ...base, 'LIST': undefined, '/tenants/t1/phones': [200, phones] }
}
