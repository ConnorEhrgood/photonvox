import type { CallInherited, CallLayer, CallPerson, CallPreview, Draft, Problem } from '../api/types'
import { formProblem, inheritRing, inheritWhere, KIND_LABEL, ringProblem, sourceWords, type OutcomeKind, type RulesForm, type Scope } from '../lib/callrules'

// "When someone calls": how long the phones ring and where a call goes when nobody answers, as one form for a person (Edit user), a site (Sites) and the whole organization
// (Call flows). The sentence under it comes from the API, which makes it with the same resolution the phones are built from (api/app/document/calls.py): this file only
// shows it, and never works out what a setting resolves to.

/** The kinds the picker offers: "their voicemail" only for a person (and not when it would duplicate the standard), a kind with nothing to choose from only while it is the chosen one. */
function kinds(d: Draft, scope: Scope, form: RulesForm, offerOwn: boolean): OutcomeKind[] {
  const out: OutcomeKind[] = ['inherit']
  if (scope === 'user' && (offerOwn || form.kind === 'own-voicemail')) out.push('own-voicemail')
  if (Object.keys(d.users ?? {}).length > 1 || form.kind === 'user') out.push('user')
  if (Object.keys(d.boxes ?? {}).length > 0 || form.kind === 'box') out.push('box')
  if (Object.keys(d.groups ?? {}).length > 0 || form.kind === 'group') out.push('group')
  if (Object.keys(d.menus ?? {}).length > 0 || form.kind === 'menu') out.push('menu')
  out.push('hangup')
  return out
}

/** The choices of the second select for a kind: key, then words. */
function choices(d: Draft, kind: OutcomeKind, self: string | undefined, current: string): [string, string][] {
  if (kind === 'user') return Object.entries(d.users ?? {}).filter(([k]) => k !== self).map(([k, u]) => [k, `${u.name} (${u.extension})`])
  if (kind === 'box') {
    const out: [string, string][] = Object.entries(d.boxes ?? {}).map(([k, b]) => [k, b.name])
    return current && !out.some(([k]) => k === current) ? [...out, [current, d.users?.[current] ? `${d.users[current].name}’s voicemail` : current]] : out
  }
  if (kind === 'group') return Object.keys(d.groups ?? {}).map((k) => [k, k])
  if (kind === 'menu') return Object.keys(d.menus ?? {}).map((k) => [k, k])
  return []
}
const TARGET_LABEL: Partial<Record<OutcomeKind, string>> = { user: 'Which extension', box: 'Which box', group: 'Which ring group', menu: 'Which menu' }

export interface CallFieldsProps {
  /** Unique on the page (ids of the fields). */
  id: string
  scope: Scope
  draft: Draft
  /** The person's own key (scope "user"). */
  self?: string
  /** Whether the person's voicemail box is on, as the form holds it (scope "user"). */
  voicemail?: boolean
  form: RulesForm
  onChange: (f: RulesForm) => void
  /** The API's answer for what the form says now, once it has one (`fresh`: it is for this state of the form, not an earlier one). */
  preview: CallPreview | null
  fresh: boolean
  failed: boolean
  /** The person pressed the button once already: the form's own problem shows. */
  tried: boolean
  /** Who this is for in the sentence's lead ("For everyone with no setting of their own"), for a site or the organization. */
  lead?: string
}

const lowerFirst = (t: string) => t.replace(/^./, (c) => c.toLowerCase())

/** What the answer says about the settings whatever the level: the resolved setting, and what "same as above" stands for. */
const shown = (p: CallPreview): { s: CallPerson | CallLayer; inherited: CallInherited } | null => {
  const s = p.view ?? p.layer
  return s ? { s, inherited: s.inherited } : null
}

/** The fields, the safety notes, the live sentence, why each part is what it is, and what is wrong with it (a problem stops it going to the phones; a note does not). */
export function CallRulesFields({ id, scope, draft, self, voicemail = true, form, onChange, preview, fresh, failed, tried, lead }: CallFieldsProps) {
  const got = preview ? shown(preview) : null
  if (!got) {
    return failed ? <p className="ph-hint" role="status">The call settings can’t be shown just now. The rest of this form still saves.</p> : <p className="ph-hint" role="status">Loading the call settings…</p>
  }
  const { s, inherited } = got
  const person = preview!.view
  const engine = person?.engine_ring_seconds ?? null
  const custom = form.custom
  const ring = ringProblem(form.ring, form.custom)
  const missing = formProblem(form)
  // Nothing above sets where calls go: "their voicemail" is what already happens, so it is not offered as a second choice.
  const offered = kinds(draft, scope, form, !!inherited.no_answer)
  const options = choices(draft, form.kind, self, form.target)
  const problems: Problem[] = preview!.problems
  const ringFrom = sourceWords(s.ring_source, scope)
  const whereFrom = sourceWords(s.no_answer?.source ?? null, scope)
  const why = person?.safety && !person.own
    ? 'A safety line keeps what the phone system has; the organization and site settings never apply to it.'
    : ringFrom === whereFrom ? `${ringFrom.replace(/^./, (c) => c.toUpperCase())} decides both.`
      : `The ring time comes from ${ringFrom}; where unanswered calls go comes from ${whereFrom}.`
  const inheriting = person?.safety ? !person.own : s.ring_source !== 'user' || s.no_answer?.source !== 'user'
  // The reason for each part is told where it is not obvious: on a person, and on a site where something comes from above it (never on the organization, whose own setting it is).
  const here = scope === 'organization' ? 'organization' : scope === 'site' ? 'site' : null
  const showWhy = inheriting && (scope === 'user' || [s.ring_source, s.no_answer?.source ?? null].some((x) => x !== null && x !== here))
  // The sentence is for what the form says now: while the form is incomplete, or the last question got no answer, a sentence from an earlier state is not shown.
  const sentence = missing ? (ring ? 'Fix the ring time to see what happens.' : `${missing.replace(/\.$/, '')} to see what happens.`) : failed ? 'Can’t check this change just now.' : null
  const targetProblem = missing && !ring ? missing : null
  return (
    <div className="pv-cr">
      <div className="ph-field">
        <label htmlFor={`${id}-ring`}>Ring for</label>
        <div className="pv-cr-ring">
          <select id={`${id}-ring`} className="ph-input" value={custom ? 'custom' : 'inherit'}
            onChange={(e) => onChange({ ...form, custom: e.target.value === 'custom', ring: e.target.value === 'custom' ? String(s.ring_seconds) : '' })}>
            <option value="inherit">{inheritRing(inherited, scope, engine)}</option>
            <option value="custom">A number of seconds</option>
          </select>
          {custom && (
            <span className="pv-cr-secs">
              <input id={`${id}-secs`} className="ph-input" type="number" inputMode="numeric" min={5} max={120} aria-label="Seconds to ring" value={form.ring}
                aria-invalid={!!ring} aria-describedby={ring ? `${id}-secs-problem` : undefined} onChange={(e) => onChange({ ...form, ring: e.target.value })} /> seconds
            </span>
          )}
        </div>
        {ring && <small className="ph-error" id={`${id}-secs-problem`}>{ring}</small>}
        {engine && !custom && (
          <div className="pv-cr-keep">
            <small className="ph-hint">The phone system has {engine} seconds for this phone; it is not set here.</small>
            <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => onChange({ ...form, custom: true, ring: String(engine) })}>Keep {engine} seconds</button>
          </div>
        )}
      </div>
      <div className="ph-field">
        <label htmlFor={`${id}-where`}>If they don’t answer</label>
        <select id={`${id}-where`} className="ph-input" value={form.kind} aria-invalid={problems.length > 0} onChange={(e) => onChange({ ...form, kind: e.target.value as OutcomeKind, target: '' })}>
          {offered.map((k) => (
            <option key={k} value={k} disabled={k === 'own-voicemail' && !voicemail}>
              {k === 'inherit' ? inheritWhere(draft, inherited, scope, self, voicemail) : `${KIND_LABEL[k]}${k === 'own-voicemail' && !voicemail ? ' (switched off)' : ''}`}
            </option>
          ))}
        </select>
        {options.length > 0 && (
          <select id={`${id}-target`} className="ph-input pv-cr-target" aria-label={TARGET_LABEL[form.kind]} value={form.target} aria-invalid={tried && !!targetProblem}
            aria-describedby={tried && targetProblem ? `${id}-target-problem` : undefined} onChange={(e) => onChange({ ...form, target: e.target.value })}>
            <option value="">Choose…</option>
            {options.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
        )}
        {tried && targetProblem && <small className="ph-error" id={`${id}-target-problem`}>{targetProblem}</small>}
        <small className="ph-hint">This also covers a busy line and Do Not Disturb.</small>
      </div>
      {person?.safety && <p className="ph-hint">This is a safety line: the organization’s and the site’s settings never apply to it. Only what is set here counts.</p>}
      {sentence
        ? <p className="pv-cr-sentence pv-cr-unsure" role="status">{sentence}</p>
        : <p className="pv-cr-sentence" aria-live="polite" data-stale={!fresh || undefined}>
          {lead && <span className="pv-cr-lead">{lead} </span>}{lead ? lowerFirst(s.sentence.text) : s.sentence.text}
        </p>}
      {!sentence && s.sentence.warning && <small className="ph-hint">{s.sentence.warning}</small>}
      {showWhy && !sentence && <small className="ph-hint pv-why"><strong>Why:</strong> {why}</small>}
      {!sentence && problems.map((p) => <small key={`${p.path}:${p.code}`} className="ph-error" role="alert">{p.message}</small>)}
      {!sentence && preview!.notes.map((p) => <small key={`${p.path}:${p.code}`} className="ph-hint">{p.message}</small>)}
    </div>
  )
}
