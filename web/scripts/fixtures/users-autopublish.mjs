// The Users page when a change puts itself on the phones (BUILD-LOG 2026-12-14), for scripts/screenshots.mjs, shaped as api/app/routes/phone_system.py answers:
// GET /tenants/t1/phone-system with `unpublished`, PUT .../draft, DELETE .../users/{key}, POST .../publish (with `based_on`) and GET .../versions. `ps` is the
// page's base phone system. Each state is a function (a fresh table for each screenshot), because what it answers changes as the page acts: the draft is as it was until
// the change is saved, a publish once asked for is listed with the state the row wants (running, on the phones, failed), and from then on what waits is as `live` says.
export function usersAutoFixtures(ps) {
  const none = { changed: false, users: [], added: [], removed: [], other: [] }
  const dee = { name: 'Dee Newhire', site: 's1', extension: '103' }
  const KEY = 'u-dee-newhire'
  const ver = (number, state, o = {}) => ({ number, state, note: '', error: '', created_by: 'Tom Tech', created_at: '2026-12-14T12:00:00Z', published_at: null,
    checks: { passed: 6, total: 6, failed: [] }, ...o })
  // Other changes already waiting (what a publish would also send): Ben's change, a user removed, and the menus and numbers.
  const others = { users: ['u-ben'], removed: [{ key: 'u-gone', name: 'Gone Away', extension: '140' }], other: ['menus', 'numbers'] }
  const base = (waiting) => ({ ...ps, unpublished: waiting ? { changed: true, added: [], ...others } : none })
  const withDee = (waiting) => ({ ...ps, draft: { ...ps.draft, users: { ...ps.draft.users, [KEY]: dee } },
    unpublished: { changed: true, users: [KEY, ...(waiting ? others.users : [])], added: [KEY], removed: waiting ? others.removed : [], other: waiting ? others.other : [] } })
  const live = (draft) => ({ ...ps, draft, unpublished: none })
  const edited = { ...ps.draft, users: { ...ps.draft.users, 'u-ada': { ...ps.draft.users['u-ada'], name: 'Ada Lovelace' } } }
  const withoutBen = (() => { const { 'u-ben': _b, ...rest } = ps.draft.users; return { ...ps.draft, users: rest } })()
  // The sequence: `before` until the change is saved, `after` once it is, `done` once its publish was asked for and the version `ends` (running, ready or failed).
  const sequence = ({ before, after, done, ends, error = '', del = false, lag = 0 }) => {
    let saved = false
    let posted = false
    let looks = 0          // `lag`: how many looks at the versions show it still being published before it ends
    const answer = () => (posted && ends === 'ready' && looks > lag ? done : saved ? after : before)
    const t = {
      '/tenants/t1/phone-system': [200, answer],
      'POST /tenants/t1/phone-system/publish': [202, () => { posted = true; return ver(4, 'queued') }],
      '/tenants/t1/phone-system/versions': [200, () => (posted ? [ver(4, looks++ < lag ? 'publishing' : ends, { error, ...(ends === 'ready' ? { published_at: '2026-12-14T12:01:00Z' } : {}) }), ver(3, ends === 'ready' && looks > lag ? 'superseded' : 'ready')] : [ver(3, 'ready')])],
    }
    if (del) t['DELETE /tenants/t1/phone-system/users/u-ben'] = [200, () => { saved = true; return after }]
    else t['PUT /tenants/t1/phone-system/draft'] = [200, () => { saved = true; return after }]
    return t
  }
  const ok = { ok: true, code: '', reason: '' }
  const SETUP = (users) => ({
    sites: [{ id: 's1', slug: 'cw-main', name: 'Main office', ready: true, code: '', reason: '' }], site: 's1', address: '1 Mill Road, Suite 200, Asheville, NC 28801', taken_over: false,
    next_extension: '104', users })
  const setupUsers = [{ key: 'u-ada', name: 'Ada Front', extension: '100', has_phone: true }, { key: 'u-ben', name: 'Ben Office', extension: '101', has_phone: true },
    { key: 'u-pat', name: 'Pat Pastor', extension: '102', has_phone: false }, { key: KEY, name: 'Dee Newhire', extension: '103', has_phone: false }]
  const afterDee = withDee(false)
  const liveDee = live(afterDee.draft)
  return {
    // Add user: the one-step flow in each of its states (a person who has nothing else waiting).
    adding: () => sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'publishing' }),
    queued: () => sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'queued' }),
    done: () => sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'ready' }),
    failed: () => sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'failed',
      error: '1 of 6 checks failed; the first: inbound +17245550110; version 3 restored' }),
    // Someone changed the phones by hand on the engine: the question first, and "Publish anyway" sends it.
    hand: () => { const hand = { status: 'changed', drift: { checked_at: null, changed: 3, missing: 1, extra: [] } }
      return sequence({ before: { ...base(false), ...hand }, after: { ...afterDee, ...hand }, done: liveDee, ends: 'ready' }) },
    // A publish that was interrupted (PhotonVox stopped while it ran): the phones may hold part of it.
    interrupted: () => sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'failed',
      error: 'publish interrupted (PhotonVox stopped while publishing it); the engine may hold part of it: publish again or undo' }),
    // Slow ones, for the dialog closed meanwhile: the version runs for a look or two before it ends.
    failedLate: () => sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'failed', lag: 1,
      error: '1 of 6 checks failed; the first: inbound +17245550110; refused before anything was written to the engine' }),
    phoneSlow: () => ({ ...sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'ready', lag: 1 }), '/tenants/t1/phones/setup': [200, SETUP(setupUsers)],
      '/tenants/t1/phones/setup?site_id=s1': [200, SETUP(setupUsers)], '/tenants/t1/phones': [200, []] }),
    // Other changes were waiting: the question, then "Publish everything" done and "Save only" kept.
    others: () => sequence({ before: base(true), after: withDee(true), done: live(withDee(true).draft), ends: 'ready' }),
    // The phone tick: on the phones, then on to Add phones with the new user chosen.
    phone: () => ({ ...sequence({ before: base(false), after: afterDee, done: liveDee, ends: 'ready' }), '/tenants/t1/phones/setup': [200, SETUP(setupUsers)],
      '/tenants/t1/phones/setup?site_id=s1': [200, SETUP(setupUsers)], '/tenants/t1/phones': [200, []] }),
    // A phone system that cannot be published yet: the user is saved, and it says why.
    blocked: () => ({ ...sequence({ before: { ...base(false), problems: [{ path: 'sites.s1.emergency_location', code: 'emergency_location_unvalidated', message: 'The Annex’s emergency address is not validated yet.' }] },
      after: { ...afterDee, problems: [{ path: 'sites.s1.emergency_location', code: 'emergency_location_unvalidated', message: 'The Annex’s emergency address is not validated yet.' }] },
      done: liveDee, ends: 'ready' }) }),
    // Edit and Remove.
    edit: () => sequence({ before: base(false), after: { ...ps, draft: edited, unpublished: { ...none, changed: true, users: ['u-ada'] } }, done: live(edited), ends: 'ready' }),
    editFailed: () => sequence({ before: base(false), after: { ...ps, draft: edited, unpublished: { ...none, changed: true, users: ['u-ada'] } }, done: live(edited), ends: 'failed',
      error: 'publish failed: the engine did not take the change (Photon has been told); version 3 restored' }),
    remove: () => ({ ...sequence({ before: base(false), after: { ...ps, draft: withoutBen, unpublished: { ...none, changed: true, removed: [{ key: 'u-ben', name: 'Ben Office', extension: '101' }] } },
      done: live(withoutBen), ends: 'ready', del: true }), '/tenants/t1/phone-system/users/u-ben/removal': [200, ok] }),
    removeOthers: () => ({ ...sequence({ before: base(true), after: { ...ps, draft: withoutBen, unpublished: { changed: true, users: ['u-ben'], added: [], removed: [{ key: 'u-ben', name: 'Ben Office', extension: '101' }, ...others.removed], other: others.other } },
      done: live(withoutBen), ends: 'ready', del: true }), '/tenants/t1/phone-system/users/u-ben/removal': [200, ok] }),
    removePhone: () => ({ '/tenants/t1/phone-system': [200, base(false)], '/tenants/t1/phone-system/users/u-pat/removal': [200, { ok: false, code: 'user_has_phone',
      reason: 'This user has a phone. Remove the phone first (Phones), then remove the user.' }] }),
  }
}
