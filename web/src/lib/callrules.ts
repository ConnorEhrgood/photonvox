import type { CallInherited, CallOutcome, CallRules, Draft } from '../api/types'

// What happens to a call nobody answers (docs/CALL-HANDLING-PLAN.md): the form's state, how it becomes the document's `call_rules`, and the words for each choice.
// Nothing here works out what a setting resolves to: the API does that, in one place (api/app/document/calls.py), and the page shows its sentence.

/** Where an unanswered call goes, as the picker offers it. `inherit`: nothing set here, so the level above (or FusionPBX's own behavior) decides. */
export type OutcomeKind = 'inherit' | 'own-voicemail' | 'user' | 'box' | 'group' | 'menu' | 'hangup'
/** The level a setting is on: one person, one site, or the whole organization. */
export type Scope = 'user' | 'site' | 'organization'

/** What a "When someone calls" form holds. `custom`: a ring time is set here, and `ring` is the seconds as typed (empty while it is being typed); `target`: the key of the person, box, ring group or menu. */
export interface RulesForm { custom: boolean; ring: string; kind: OutcomeKind; target: string }

export const RING_MIN = 5
export const RING_MAX = 120

/** The form for a setting that is stored: what the person or the default says now. `self`: the person's own key (their voicemail is `{voicemail: self}`). */
export function formOf(rules: CallRules | null | undefined, self?: string): RulesForm {
  const o = rules?.no_answer
  const ring = rules?.ring_seconds != null ? String(rules.ring_seconds) : ''
  const custom = ring !== ''
  if (!o) return { custom, ring, kind: 'inherit', target: '' }
  if ('hangup' in o) return { custom, ring, kind: 'hangup', target: '' }
  if ('user' in o) return { custom, ring, kind: 'user', target: o.user }
  if ('group' in o) return { custom, ring, kind: 'group', target: o.group }
  if ('menu' in o) return { custom, ring, kind: 'menu', target: o.menu }
  if ('voicemail' in o) return o.voicemail === self ? { custom, ring, kind: 'own-voicemail', target: '' } : { custom, ring, kind: 'box', target: o.voicemail }
  return { custom, ring, kind: 'inherit', target: '' }
}

/** The ring time as typed: its problem in words (a whole number of seconds from 5 to 120), or null when it is fine. Empty is fine only while no ring time is set here (`custom` false). */
export function ringProblem(ring: string, custom = true): string | null {
  if (!ring.trim()) return custom ? 'Enter the number of seconds, from 5 to 120.' : null
  const n = Number(ring)
  return /^\d+$/.test(ring.trim()) && n >= RING_MIN && n <= RING_MAX ? null : `Ring for a whole number of seconds from ${RING_MIN} to ${RING_MAX}.`
}

/** What is still missing from the form before it can be saved or checked, in words, or null. */
export function formProblem(f: RulesForm): string | null {
  const ring = ringProblem(f.ring, f.custom)
  if (ring) return ring
  if ((f.kind === 'user' || f.kind === 'box' || f.kind === 'group' || f.kind === 'menu') && !f.target) {
    return { user: 'Choose who the call rings.', box: 'Choose the voicemail box.', group: 'Choose the ring group.', menu: 'Choose the menu.' }[f.kind]
  }
  return null
}

/** The outcome the form says, or null when it says nothing (inherit). Only for a form with no problem. */
export function outcomeOf(f: RulesForm, self?: string): CallOutcome | null {
  switch (f.kind) {
    case 'own-voicemail': return self ? { voicemail: self } : null
    case 'user': return { user: f.target }
    case 'box': return { voicemail: f.target }
    case 'group': return { group: f.target }
    case 'menu': return { menu: f.target }
    case 'hangup': return { hangup: true }
    default: return null
  }
}

/** The settings the form says, over what was stored (the parts the form does not show, a busy line's and an offline phone's, are kept as they were); null when nothing is set
 *  at all. Only for a form with no problem. */
export function rulesOf(f: RulesForm, was: CallRules | null | undefined, self?: string): CallRules | null {
  const o = outcomeOf(f, self)
  const out: CallRules = {
    ...(f.custom && f.ring.trim() ? { ring_seconds: Number(f.ring) } : {}),
    ...(o ? { no_answer: o } : {}),
    ...(was?.busy ? { busy: was.busy } : {}),
    ...(was?.offline ? { offline: was.offline } : {}),
  }
  return Object.keys(out).length ? out : null
}

/** Whether two forms are the same setting (nothing to save). */
export const sameForm = (a: RulesForm, b: RulesForm): boolean => a.custom === b.custom && (!a.custom || a.ring.trim() === b.ring.trim()) && a.kind === b.kind && a.target === b.target

/** A place a call can go, in words that follow "the call goes to" (a noun): "Pat Pastor (100)", "the General mailbox", "Pat’s voicemail". */
export function outcomeNoun(d: Draft, o: CallOutcome | null | undefined, self?: string): string {
  if (!o) return 'their own voicemail'
  if ('hangup' in o) return 'nowhere: the call ends'
  if ('user' in o) { const u = d.users?.[o.user]; return u ? `${u.name} (${u.extension})` : 'someone who is not there' }
  if ('group' in o) return `the ring group “${o.group}”`
  if ('menu' in o) return `the menu “${o.menu}”`
  const v = o.voicemail
  if (v === self) return 'their own voicemail'
  const box = d.boxes?.[v]
  if (box) return /mailbox|voicemail/i.test(box.name) ? `the ${box.name}` : `the ${box.name} mailbox`
  return d.users?.[v] ? `${d.users[v].name}’s voicemail` : 'a voicemail box that is not there'
}

/** Where a setting comes from, in words ("the organization setting"). null: nothing sets it, so it is what the phone system does on its own. */
export function sourceWords(source: 'user' | 'site' | 'organization' | 'site-unreachable' | null | undefined, scope: Scope = 'user'): string {
  if (source === 'user') return scope === 'user' ? 'this person’s own setting' : 'a person’s own setting'
  if (source === 'site') return 'the site setting'
  if (source === 'organization') return 'the organization setting'
  if (source === 'site-unreachable') return 'the site’s offline setting'
  return 'the phone system’s standard'
}

/** The first choice of "Ring for": what a person gets when nothing is set here, said with its number. */
export function inheritRing(i: CallInherited | undefined, scope: Scope, engine?: number | null): string {
  if (engine) return `Not set here (the phone system has ${engine} seconds)`
  const n = i?.ring_seconds ?? 30
  const where = i?.ring_source === 'organization' ? (scope === 'user' ? 'Use the organization setting' : 'Same as the organization')
    : i?.ring_source === 'site' ? 'Use the site setting' : 'Use the standard time'
  return `${where} (${n} seconds)`
}

/** The first choice of "If they don't answer": what happens when nothing is set here. `voicemail`: the person's box is on. */
export function inheritWhere(d: Draft, i: CallInherited | undefined, scope: Scope, self: string | undefined, voicemail: boolean): string {
  const o = i?.no_answer
  if (!o) {
    if (scope === 'organization') return 'Their own voicemail, if they have one (the standard)'
    if (scope === 'site') return 'Same as the organization (their own voicemail)'
    return voicemail ? 'Their voicemail (the standard)' : 'The call ends (they have no voicemail)'
  }
  const what = outcomeNoun(d, o.outcome, self)
  return `${o.source === 'organization' ? (scope === 'user' ? 'Use the organization setting' : 'Same as the organization') : 'Use the site setting'} (${what})`
}

/** What each kind is called in the picker. */
export const KIND_LABEL: Record<Exclude<OutcomeKind, 'inherit'>, string> = {
  'own-voicemail': 'Their voicemail', user: 'Another extension', box: 'A shared voicemail box', group: 'A ring group', menu: 'A menu', hangup: 'The call ends',
}
