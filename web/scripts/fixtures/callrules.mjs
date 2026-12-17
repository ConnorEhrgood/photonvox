// "When someone calls" (Edit user), "When nobody answers" (Call flows, Sites) and what each change does on its way to the phones (BUILD-LOG 2026-12-18), for
// scripts/screenshots.mjs, shaped as api/app/routes/phone_system.py answers: GET .../phone-system, PUT .../draft, POST .../publish, GET .../versions,
// GET .../call-rules and POST .../call-rules/preview. The sentences are made by a small stand-in for api/app/document/calls.py (the real resolver is the API's; this
// only has to look the same). Each state is a function (a fresh table for each screenshot): what it answers changes as the page acts.
export function callRulesFixtures(ps) {
  const SAFETY = /\b(elevator|alarm|fire|panic|life.?safety)\b/i
  const boxes = { general: { name: 'General mailbox', email: 'office@example.com' }, office: { name: 'Office voicemail', email: 'office@example.com' } }
  const NONE = { changed: false, users: [], added: [], removed: [], other: [] }
  const ENGINE = { 'u-lift': 120 }                                    // a phone system taken over in place: the Elevator already rings 120 seconds
  const draftOf = ({ org = null, pat = null, patVoicemail = true, site = null, ben = null } = {}) => ({
    ...ps.draft, boxes,
    users: { ...ps.draft.users, 'u-lift': { name: 'Elevator', site: 's1', extension: '701' },
      'u-pat': { ...ps.draft.users['u-pat'], voicemail: patVoicemail, ...(pat ? { call_rules: pat } : {}) }, ...(ben ? { 'u-ben': { ...ps.draft.users['u-ben'], call_rules: ben } } : {}) },
    sites: { ...ps.draft.sites, ...(site ? { s1: { ...ps.draft.sites.s1, call_rules: site } } : {}) }, ...(org ? { call_rules: org } : {}),
  })
  const layers = (d, uid) => {
    const u = d.users[uid]
    const safety = SAFETY.test(u.name)
    return [['user', u.call_rules ?? null], ['site', safety ? null : d.sites[u.site]?.call_rules ?? null], ['organization', safety ? null : d.call_rules ?? null]]
  }
  const first = (ls, f) => { for (const [source, r] of ls) if (r?.[f] != null) return { value: r[f], source } ; return null }
  const noun = (d, o, voicemail = true) => !o ? (voicemail ? 'voicemail' : 'end')
    : o.hangup ? 'the call ends' : o.user ? `ring ${d.users[o.user].name}` : o.group ? `ring the group “${o.group}”` : o.menu ? `go to the menu “${o.menu}”`
    : o.voicemail in d.users ? `go to ${d.users[o.voicemail].name}’s voicemail` : `go to the ${/mailbox|voicemail/i.test(d.boxes[o.voicemail].name) ? d.boxes[o.voicemail].name : `${d.boxes[o.voicemail].name} mailbox`}`
  const effective = (d, uid, ls = layers(d, uid)) => {
    const ring = first(ls, 'ring_seconds')
    const na = first(ls, 'no_answer')
    return { ring_seconds: ring?.value ?? ENGINE[uid] ?? 30, ring_source: ring?.source ?? null, no_answer: na ? { outcome: na.value, source: na.source, path: '' } : null }
  }
  const sentence = (d, uid, ls, lead = 'Calls ring here for') => {
    const e = effective(d, uid, ls)
    const voicemail = d.users[uid].voicemail !== false
    if (!e.no_answer && !voicemail) return { text: `No voicemail. Calls end after ${e.ring_seconds} seconds.`, seconds: e.ring_seconds, warning: '' }
    const o = e.no_answer?.outcome
    let then = `then ${noun(d, o, voicemail)}`
    let seconds = e.ring_seconds
    if (o?.user) { const t = effective(d, o.user); seconds += t.ring_seconds; then = `then ring ${d.users[o.user].name} for up to ${t.ring_seconds} seconds, then go to voicemail` }
    if (o?.hangup) then = 'then the call ends'
    return { text: `${lead} ${e.ring_seconds} seconds, ${then}.`, seconds, warning: seconds > 60 ? `A caller can wait up to ${seconds} seconds before this ends.` : '' }
  }
  const personView = (d, uid) => {
    const u = d.users[uid]
    const e = effective(d, uid)
    const bare = effective(d, uid, layers(d, uid).map(([s, r]) => [s, s === 'user' ? null : r]))
    return { name: u.name, extension: u.extension, site: u.site, voicemail: u.voicemail !== false, own: u.call_rules ?? null,
      engine_ring_seconds: ENGINE[uid] && !u.call_rules?.ring_seconds ? ENGINE[uid] : null, ...e, busy: null, offline: null, sentence: sentence(d, uid),
      safety: SAFETY.test(u.name), inherited: { ring_seconds: bare.ring_seconds, ring_source: bare.ring_source, no_answer: bare.no_answer } }
  }
  const layerView = (d, site) => {
    const probe = { ...d, users: { ...d.users, '(someone)': { name: 'Someone', site: site ?? '', extension: '100' } }, sites: { ...d.sites } }
    const here = Object.entries(d.users).filter(([, u]) => site == null || u.site === site)
    const ls = layers(probe, '(someone)').map(([s, r]) => [s, site == null && s === 'site' ? null : r])
    const bareLs = ls.map(([s, r]) => [s, (site == null && s === 'organization') || (site != null && s === 'site') ? null : r])
    const e = effective(probe, '(someone)', ls)
    const b = effective(probe, '(someone)', bareLs)
    const sent = sentence(probe, '(someone)', ls, 'Calls ring for')
    if (!e.no_answer) sent.text = sent.text.replace('then voicemail', 'then go to their own voicemail')
    const has = (u) => u.call_rules && ['ring_seconds', 'no_answer'].some((k) => u.call_rules[k] != null)
    return { sentence: sent, ring_seconds: e.ring_seconds, ring_source: e.ring_source, no_answer: e.no_answer, inherited: { ring_seconds: b.ring_seconds, ring_source: b.ring_source, no_answer: b.no_answer },
      keep: here.filter(([, u]) => SAFETY.test(u.name)).map(([k]) => k), own: here.filter(([, u]) => !SAFETY.test(u.name) && has(u)).map(([k]) => k),
      follow: here.filter(([, u]) => !SAFETY.test(u.name) && !has(u)).map(([k]) => k), sites: site == null ? Object.keys(d.sites).filter((k) => d.sites[k].call_rules) : [] }
  }
  const callView = (d) => ({ organization: d.call_rules ?? null, can_edit_organization: true, organization_view: layerView(d), sites: Object.fromEntries(Object.entries(d.sites).map(([k, s]) => [k, s.call_rules ?? null])),
    site_views: Object.fromEntries(Object.keys(d.sites).map((k) => [k, layerView(d, k)])), users: Object.fromEntries(Object.keys(d.users).map((k) => [k, personView(d, k)])), changes: [] })
  const problemsOf = (d, uid, rules, voicemail) => {
    const o = rules?.no_answer
    if (o?.voicemail === uid && voicemail === false) return [{ path: `users.${uid}.call_rules.no_answer`, code: 'rule_voicemail_off', message: `${d.users[uid].name}’s voicemail is switched off, so a call can't go there.` }]
    if (o?.user === uid) return [{ path: `users.${uid}.call_rules.no_answer`, code: 'rule_loops_back', message: `${d.users[uid].name} sends calls to their own extension. Choose somewhere else.` }]
    return []
  }
  const notesOf = (d, rules) => (rules?.no_answer?.voicemail === 'general' ? [] : [])
  const ver = (number, state, o = {}) => ({ number, state, note: '', error: '', created_by: 'Tom Tech', created_at: '2026-12-18T12:00:00Z', published_at: state === 'ready' ? '2026-12-18T12:01:00Z' : null,
    checks: { passed: 6, total: 6, failed: [] }, ...o })
  const unpublished = (d, was) => {
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)
    const users = Object.keys(d.users).filter((k) => !same(d.users[k], was.users[k]))
    const other = [...(same(d.call_rules ?? null, was.call_rules ?? null) ? [] : ['call_rules']),
      ...(same(Object.values(d.sites).map((s) => s.call_rules ?? null), Object.values(was.sites).map((s) => s.call_rules ?? null)) ? [] : ['site_call_rules']), ...(was.waiting ? ['menus', 'numbers'] : [])]
    return { changed: !!users.length || !!other.length, users, added: [], removed: [], other }
  }
  /** The page as a state machine: the draft until the change is saved, then what the PUT sent; a publish asked for is listed running, then ended as `ends` says. */
  const machine = (o = {}) => () => {
    const was = { ...draftOf(o.was ?? {}), waiting: !!o.waiting }
    let d = draftOf(o.start ?? o.was ?? {})
    let posted = false
    let looks = 0
    const summary = () => ({ ...ps, draft: d, unpublished: unpublished(d, was), draft_updated_at: `2026-12-18T12:00:0${posted ? 1 : 0}Z` })
    return {
      '/tenants/t1/phone-system': [200, () => (posted && looks > 1 && o.ends !== 'failed' ? { ...summary(), unpublished: NONE } : summary())],
      'PUT /tenants/t1/phone-system/draft': [200, (b) => { d = b.document; return summary() }],
      'POST /tenants/t1/phone-system/publish': [202, () => { posted = true; return ver(4, 'queued') }],
      '/tenants/t1/phone-system/versions': [200, () => (posted ? [ver(4, looks++ < 1 ? 'publishing' : (o.ends ?? 'ready'), { error: o.error ?? '' }), ver(3, 'superseded')] : [ver(3, 'ready')])],
      '/tenants/t1/phone-system/call-rules': [200, () => callView(d)],
      'POST /tenants/t1/phone-system/call-rules/preview': [200, (b) => {
        const nd = JSON.parse(JSON.stringify(d))
        if (b.scope === 'organization') nd.call_rules = b.call_rules
        else if (b.scope === 'site') nd.sites[b.key].call_rules = b.call_rules
        else { nd.users[b.key].call_rules = b.call_rules; if (b.voicemail !== undefined) nd.users[b.key].voicemail = b.voicemail }
        const problems = b.scope === 'user' ? problemsOf(nd, b.key, b.call_rules, b.voicemail ?? nd.users[b.key].voicemail) : []
        return { problems, notes: notesOf(nd, b.call_rules), ...(b.scope === 'user' ? { view: personView(nd, b.key) } : { layer: layerView(nd, b.scope === 'site' ? b.key : undefined) }) }
      }],
    }
  }
  const ORG = { ring_seconds: 25, no_answer: { voicemail: 'general' } }
  const PAT = { ring_seconds: 20, no_answer: { voicemail: 'office' } }
  return {
    // Edit user (Pat): the organization's default followed; Pat's own; refused (their voicemail is off); the Elevator; and the change on its way and done.
    editInherit: machine({ was: { org: ORG } }),
    editOwn: machine({ was: { org: ORG, pat: PAT } }),
    editProblem: machine({ was: { org: ORG, patVoicemail: false } }),
    editLift: machine({ was: { org: ORG } }),
    editDone: machine({ was: { org: ORG }, ends: 'ready' }),
    editFailed: machine({ was: { org: ORG }, ends: 'failed', error: '1 of 6 checks failed; the first: inbound +17245550110; version 3 restored' }),
    // Call flows' "When nobody answers" (the organization), with and without people who have their own, and the change going out.
    orgNone: machine({ was: {} }),
    org: machine({ was: { org: ORG, ben: { ring_seconds: 15 } } }),
    orgDone: machine({ was: {}, ends: 'ready' }),
    orgOthers: machine({ was: {}, waiting: true }),
    // Sites: the column, and one site's dialog.
    sites: machine({ was: { org: ORG, site: { ring_seconds: 40 } } }),
  }
}
