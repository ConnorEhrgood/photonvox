// The Users page's add, edit and remove flow (BUILD-LOG 2026-12-13), for scripts/screenshots.mjs, shaped as api/app/routes/phone_system.py answers:
// GET /tenants/t1/phone-system with `unpublished` (what the draft holds that the phones do not have), PUT .../draft, GET .../users/{key}/removal,
// POST .../publish and GET .../versions. `ps` is the page's base phone system; each state is a table of fixtures laid over the defaults (a function: a fresh
// table for each screenshot, for the states that remember what was done).
export function usersFlowFixtures(ps) {
  const dee = { name: 'Dee Newhire', site: 's1', extension: '103', email: 'dee@example.com' }
  const withDee = { ...ps, draft: { ...ps.draft, users: { ...ps.draft.users, 'u-dee-newhire': dee } },
    unpublished: { changed: true, users: ['u-dee-newhire', 'u-ben'], added: ['u-dee-newhire'], removed: [{ key: 'u-gone', name: 'Gone Away', extension: '140' }] } }
  const cy = { name: 'Cy New', site: 's1', extension: '103' }
  const afterAdd = (live) => ({ ...ps, draft: { ...ps.draft, users: { ...ps.draft.users, 'u-cy-new': cy } },
    unpublished: live ? { changed: false, users: [], added: [], removed: [] } : { changed: true, users: ['u-cy-new'], added: ['u-cy-new'], removed: [] } })
  const clean = { ...ps, unpublished: { changed: false, users: [], added: [], removed: [] } }
  const ver = (number, state) => ({ number, state, note: '', error: '', created_by: 'Tom Tech', created_at: '2026-12-13T12:00:00Z', published_at: null, checks: { passed: 6, total: 6, failed: [] } })
  // The whole sequence on one table: the draft is as it was until the add is saved; a publish, once asked for, is listed as waiting at the first look
  // and running at the next, and from then on nothing is waiting.
  const publishing = (before, after, live) => {
    let saved = false
    let looks = -1
    return { '/tenants/t1/phone-system': [200, () => (looks > 0 ? live : saved ? after : before)], 'PUT /tenants/t1/phone-system/draft': [200, () => { saved = true; return after }],
      'POST /tenants/t1/phone-system/publish': [202, () => { looks = 0; return ver(4, 'queued') }],
      '/tenants/t1/phone-system/versions': [200, () => (looks < 0 ? [ver(3, 'ready')] : looks++ === 0 ? [ver(4, 'queued'), ver(3, 'ready')] : [ver(4, 'ready'), ver(3, 'superseded')])] }
  }
  const refused = (code, reason) => ({ ok: false, code, reason })
  return {
    page: { '/tenants/t1/phone-system': [200, withDee] },
    // Add: a fresh dialog; its errors; the success state with the user not on the phones yet; the same once they are, with the phone button on.
    add: () => publishing(clean, afterAdd(false), afterAdd(true)),
    addPublishing: () => publishing(clean, afterAdd(false), afterAdd(true)),
    edit: { '/tenants/t1/phone-system': [200, withDee] },
    removeOk: { '/tenants/t1/phone-system': [200, withDee], '/tenants/t1/phone-system/users/u-ben/removal': [200, { ok: true, code: '', reason: '' }] },
    removeNew: { '/tenants/t1/phone-system': [200, withDee], '/tenants/t1/phone-system/users/u-dee-newhire/removal': [200, { ok: true, code: '', reason: '' }] },
    removeUsed: { '/tenants/t1/phone-system': [200, withDee], '/tenants/t1/phone-system/users/u-ada/removal': [200, refused('user_in_use',
      'This user is still used by the ring group “everyone” and the number “+17245550123”. Take them out of there first (Call flows), then remove them.')] },
    removePhone: { '/tenants/t1/phone-system': [200, withDee], '/tenants/t1/phone-system/users/u-pat/removal': [200, refused('user_has_phone',
      'This user has a phone. Remove the phone first (Phones), then remove the user.')] },
    removeOriginal: { '/tenants/t1/phone-system': [200, withDee], '/tenants/t1/phone-system/users/u-ada/removal': [200, refused('user_not_removable',
      'This user’s extension was there before PhotonVox managed the phone system, so it is never removed here. Ask Photon.')] },
  }
}
