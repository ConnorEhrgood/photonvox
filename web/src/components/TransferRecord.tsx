import { useState, type FormEvent } from 'react'
import type { TransferProblem } from '../api/transfers'
import { ago, phone } from '../lib/format'
import { ADDRESS_FIELDS, differences, idOf, isOver, LABEL, SECRETS, STATES, unsure, type FieldKey } from '../lib/transfers'
import { toE164 } from '../pages/Numbers'
import { about, type Desk, Field, goTo, Outcome, problemsAt, Refusals, SaveBar, savedOnlyHere, Theirs } from './TransferBits'
import { StatusBadge } from './ui'

const PLACE = 'record'
const RECORD_FIELDS: FieldKey[] = ['holder.name', 'holder.signer', 'holder.billing_number', 'holder.account_number', 'holder.pin', ...ADDRESS_FIELDS.map((k): FieldKey => `holder.address.${k}`),
  'scope.type', 'scope.rest', 'scope.new_billing_number']
/** The fields that take any words, and how long the API lets them be. */
const TEXTS: FieldKey[] = ['holder.name', 'holder.signer', 'holder.address.street', 'holder.address.unit', 'holder.address.city']
const LONGEST: Partial<Record<FieldKey, number>> = { 'holder.address.unit': 60, 'holder.address.city': 100, 'holder.billing_number': 30, 'holder.address.zip': 10, 'holder.account_number': 60, 'holder.pin': 30 }
/** What "Use the whole record" writes. */
const FROM_RECORD: FieldKey[] = ['holder.name', 'holder.signer', 'holder.billing_number', 'holder.account_number', ...ADDRESS_FIELDS.map((k): FieldKey => `holder.address.${k}`)]
const E164 = /^\+1[2-9][0-9]{2}[2-9][0-9]{6}$/
/** A number as it is read ("(724) 555-0142"), unless somebody is typing it. */
const shown = (desk: Desk, k: FieldKey) => desk.edits.typed(k) ?? phone(desk.edits.value(k))

/** Step 2: the customer's details as the old provider has them, and which of the account's numbers move. */
export function TransferRecord({ desk }: { desk: Desk }) {
  const { t, edits } = desk
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-record">
      <h2 id="pv-tr-h-record">2. The old provider’s record</h2>
      {t.can.edit && <p className="ph-hint">Write everything exactly as the old provider has it. Most refusals are a name or an address that differs from their record. The latest bill shows most of it.</p>}
      {t.can.edit ? <><AskForRecord desk={desk} /><RecordForm desk={desk} /></> : <ReadOnly desk={desk} />}
      {!t.can.edit && edits.changed.some((k) => RECORD_FIELDS.includes(k)) && <TooLate desk={desk} />}
    </section>
  )
}

/** A field's value in words: the choices are stored as short names. */
const CHOICES: Record<string, string> = { full: 'All of them', partial: 'Only some', keep: 'They stay with the old provider', disconnect: 'The old provider ends them' }
const say = (k: FieldKey, v: string) => (k === 'scope.type' || k === 'scope.rest' ? CHOICES[v] ?? v : v)

/** Somebody sent the transfer while this person was typing: what they typed isn't lost, only not saved. */
function TooLate({ desk }: { desk: Desk }) {
  const { edits } = desk
  const typed = edits.changed.filter((k) => RECORD_FIELDS.includes(k))
  return (
    <div className="ph-banner ph-banner-warning" role="alert">
      <p>The transfer can’t be changed any more, so what you typed isn’t saved:</p>
      <ul className="pv-plain">{typed.map((k) => <li key={k}>{LABEL[k]}{(SECRETS as readonly string[]).includes(k) ? '' : `: ${say(k, edits.value(k))}`}</li>)}</ul>
      <p>Tell Telnyx in a message below if it matters.</p>
      <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => edits.drop(RECORD_FIELDS)}>Clear</button>
    </div>
  )
}

function RecordForm({ desk }: { desk: Desk }) {
  const { t, edits } = desk
  const [tried, setTried] = useState(false)
  const moving = new Set(t.numbers.map((n) => n.number))
  const value = (k: FieldKey) => edits.value(k)
  const billing = toE164(value('holder.billing_number'))
  const partial = value('scope.type') === 'partial'
  const ends = value('scope.rest') === 'disconnect'
  const needsNew = partial && !ends && moving.has(billing)
  const others = (t.record.numbers ?? []).filter((n) => !moving.has(n))
  const stays = toE164(value('scope.new_billing_number'))
  const wrong: Partial<Record<FieldKey, string>> = {
    ...Object.fromEntries(TEXTS.filter((k) => /[<>]/.test(value(k))).map((k) => [k, 'Leave out < and >.'])),
    ...(value('holder.billing_number').trim() && !E164.test(billing) ? { 'holder.billing_number': 'Write all ten digits, for example (724) 555-0100.' } : {}),
    ...(value('holder.address.zip').trim() && !/^\d{5}(-\d{4})?$/.test(value('holder.address.zip').trim()) ? { 'holder.address.zip': 'Five digits.' } : {}),
    ...(needsNew && value('scope.new_billing_number').trim() ? (!E164.test(stays) ? { 'scope.new_billing_number': 'Write all ten digits, for example (724) 555-0100.' }
      : moving.has(stays) ? { 'scope.new_billing_number': 'This number moves too. Choose one that stays.' } : {}) : {}),
  }
  const first = (Object.keys(wrong) as FieldKey[])[0]
  const on = (k: FieldKey, o: { hint?: boolean; refused?: TransferProblem[] } = {}) => ({
    ...about(desk, k, { ...o, problem: tried ? wrong[k] : null }), className: 'ph-input', autoComplete: 'off',
    onChange: (e: { target: { value: string } }) => edits.set(k, e.target.value),
  })
  const text = (k: FieldKey, hint?: string, more: Record<string, unknown> = {}) => {
    const refused = problemsAt(t, { fix: k })
    return <Field desk={desk} k={k} label={LABEL[k]} hint={hint} problem={tried ? wrong[k] : null} refused={refused}><input {...on(k, { hint: !!hint, refused })} value={value(k)} maxLength={LONGEST[k] ?? 200} {...more} /></Field>
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setTried(true)
    if (first) goTo(idOf(first))
    else void desk.save(PLACE, RECORD_FIELDS)
  }
  const address = problemsAt(t, { fix: 'holder.address' })
  const scope = problemsAt(t, { fix: 'scope' })
  return (
    <form noValidate onSubmit={submit}>
      <div className="pv-tr-pair">
        {text('holder.name', 'The company or person the bill is made out to.')}
        {text('holder.signer', 'The person the old provider knows as the one who may make changes. They sign the letter.')}
      </div>
      <div className="pv-tr-pair">
        {text('holder.billing_number', 'The number the bill is under. It is often at the top of the bill.', { inputMode: 'tel', value: shown(desk, 'holder.billing_number') })}
        <Secret desk={desk} k="holder.account_number" hint="It is on the bill." />
        <Secret desk={desk} k="holder.pin" hint="Only if the old provider uses one. Some call it a passcode or a transfer PIN." />
      </div>
      <fieldset className="pv-tr-set" aria-describedby={address.length ? 'pv-tr-address-refused' : undefined}>
        <legend>Address, exactly as in the old provider’s record</legend>
        <Refusals id="pv-tr-address-refused" list={address} />
        <div className="pv-tr-pair">{text('holder.address.street')}{text('holder.address.unit')}</div>
        <div className="pv-row">
          {text('holder.address.city')}
          <Field desk={desk} k="holder.address.state" label="State">
            <select {...on('holder.address.state')} value={value('holder.address.state')}><option value="">Choose…</option>{STATES.map((s) => <option key={s} value={s}>{s}</option>)}</select>
          </Field>
          {text('holder.address.zip', undefined, { inputMode: 'numeric' })}
        </div>
      </fieldset>
      <fieldset className="pv-tr-set" id={idOf('scope.type')} tabIndex={-1} aria-describedby={scope.length ? 'pv-tr-scope-refused' : undefined}>
        <legend>Which of the account’s numbers move?</legend>
        <Refusals id="pv-tr-scope-refused" list={scope} />
        <label className="ph-check"><input type="radio" name="pv-tr-scope" checked={value('scope.type') === 'full'} onChange={() => edits.set('scope.type', 'full')} /> {CHOICES.full}</label>
        <label className="ph-check"><input type="radio" name="pv-tr-scope" checked={partial}
          onChange={() => { edits.set('scope.type', 'partial'); if (!value('scope.rest')) edits.set('scope.rest', 'keep') }} /> Only {t.numbers.length === 1 ? 'the number' : `the ${t.numbers.length} numbers`} above; the account has others</label>
        {edits.theirs['scope.type'] !== undefined && <Theirs desk={desk} k="scope.type" label={LABEL['scope.type']} theirs={edits.theirs['scope.type']} say={(v) => say('scope.type', v)} />}
        {partial && (
          <fieldset className="pv-tr-set pv-tr-inner" id={idOf('scope.rest')} tabIndex={-1}>
            <legend>What happens to the others?</legend>
            <label className="ph-check"><input type="radio" name="pv-tr-rest" checked={value('scope.rest') === 'keep'} onChange={() => edits.set('scope.rest', 'keep')} /> {CHOICES.keep}</label>
            <label className="ph-check"><input type="radio" name="pv-tr-rest" checked={ends} onChange={() => edits.set('scope.rest', 'disconnect')} /> {CHOICES.disconnect}</label>
            {ends && <p className="ph-hint pv-warning">The customer then loses those numbers for good. Only if they asked for that.</p>}
            {others.length > 0 && <p className="ph-hint">The old provider’s record names {others.length === 1 ? 'this one' : 'these'}: {others.map(phone).join(', ')}.</p>}
            {edits.theirs['scope.rest'] !== undefined && <Theirs desk={desk} k="scope.rest" label={LABEL['scope.rest']} theirs={edits.theirs['scope.rest']} say={(v) => say('scope.rest', v)} />}
          </fieldset>
        )}
        {needsNew && (
          <Field desk={desk} k="scope.new_billing_number" label={LABEL['scope.new_billing_number']} problem={tried ? wrong['scope.new_billing_number'] : null} refused={problemsAt(t, { fix: 'scope.new_billing_number' })}
            hint="The main billing number moves, so one of the numbers that stay has to take its place on the old provider’s bill.">
            <input {...on('scope.new_billing_number', { hint: true, refused: problemsAt(t, { fix: 'scope.new_billing_number' }) })} inputMode="tel" value={shown(desk, 'scope.new_billing_number')} maxLength={30} />
          </Field>
        )}
      </fieldset>
      <SaveBar desk={desk} place={PLACE} keys={RECORD_FIELDS} submit />
    </form>
  )
}

/** An account number or a PIN. What is stored is only described. What is typed is covered, and neither kept nor filled in by the browser: a text field without a history, a spelling
 *  check (some send the text away) or a password manager's offer. */
function Secret({ desk, k, hint }: { desk: Desk; k: 'holder.account_number' | 'holder.pin'; hint: string }) {
  const { t, edits } = desk
  const [plain, setPlain] = useState(false)
  const typed = edits.typed(k) ?? ''
  const out = edits.typed(k) === ''                      // to be taken out with the next save
  const stored = k === 'holder.pin' ? t.holder.pin : t.holder.account_number
  const refused = problemsAt(t, { fix: k })
  const label = LABEL[k]
  const name = k === 'holder.pin' ? 'PIN' : 'account number'
  return (
    <Field desk={desk} k={k} label={label} refused={refused}
      hint={<>{!stored.set ? 'Not set.' : out ? <strong>Is taken out when you save.</strong> : <><strong>Set{stored.ends_in ? `, ends in ${stored.ends_in}` : ''}.</strong> Type here only to replace it.</>} {hint}</>}>
      <span className="pv-tr-secret">
        <input {...about(desk, k, { hint: true, refused })} className={`ph-input${plain ? '' : ' pv-tr-covered'}`} type="text" value={typed} maxLength={LONGEST[k]}
          autoComplete="off" autoCorrect="off" autoCapitalize="off" spellCheck={false} data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"
          onChange={(e) => { if (e.target.value) edits.set(k, e.target.value); else edits.drop([k]) }} />
        {typed ? <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" aria-pressed={plain} aria-label={`Show the ${name}`} onClick={() => setPlain(!plain)}>{plain ? 'Hide' : 'Show'}</button>
          : stored.set && <button type="button" className="ph-btn ph-btn-ghost ph-btn-sm" aria-label={out ? `Keep the ${name}` : `Take the ${name} out`} onClick={() => { if (out) edits.drop([k]); else edits.set(k, '') }}>{out ? 'Keep it' : 'Take out'}</button>}
      </span>
    </Field>
  )
}

/** "Get the record": some old providers answer with what they have, once the customer agreed. */
function AskForRecord({ desk }: { desk: Desk }) {
  const { t, one, edits, change, look } = desk
  const { record } = t
  const [agreed, setAgreed] = useState(false)
  const found = record.state === 'got' && record.holder ? differences(record.holder, edits.value, { typed: edits.typed('holder.account_number'), stored: t.holder.account_number }) : []
  const unsaved = edits.changed.some((k) => k !== 'note' && k !== 'day')
  const ask = () => one.run('ask', async () => {
    try { await change((p) => desk.api.post(`${p}/record`, { customer_agreed: true })) } catch (e) {
      // The answer was lost: asked already, as the transfer says it now, is asked.
      const now = unsure(e) ? await look() : null
      if (now?.record.state !== 'asked' && now?.record.state !== 'got') throw e
    }
    setAgreed(false)
    return null
  })
  const useAll = () => one.run('ask', async () => {
    const after = await change((p) => desk.api.patch(p, { from_record: true }))
    edits.drop(FROM_RECORD)
    return after?.error ? savedOnlyHere(after.error) : 'Saved, as the old provider has it.'
  })
  const button = record.state === 'none' ? 'Get the record' : 'Ask again'
  return (
    <div className="pv-tr-ask">
      <h3>{record.state === 'got' ? 'What the old provider has' : 'Get the record from the old provider'}</h3>
      {record.state === 'asked' && <p role="status"><span className="ph-spinner" aria-hidden="true" /> Asked{record.asked_at ? ` ${ago(record.asked_at)}` : ''}. The answer appears here by itself. You can go on meanwhile.</p>}
      {record.state === 'failed' && <p className="ph-error">The old provider gave no record. {record.detail} Go by the latest bill instead.</p>}
      {record.state === 'got' && (record.holder ? (
        <div role="status">
          {record.provider && <p>Old provider: <strong>{record.provider}</strong></p>}
          {found.length === 0 ? <p><StatusBadge tone="ok">The same</StatusBadge> What is written below agrees with the old provider’s record.{record.holder.account_number?.set && ' Of the account number only the end is known here: compare the rest with the bill.'}</p> : (
            <>
              <p><StatusBadge tone="warning">Differs</StatusBadge> The old provider’s record says something else for {found.length === 1 ? 'one field' : `${found.length} fields`}:</p>
              <ul className="pv-plain pv-tr-differs">{found.map(({ key, theirs }) => (
                <li key={key}><span><span className="ph-hint">{LABEL[key]}:</span> <strong>{key === 'holder.billing_number' ? phone(theirs) : theirs}</strong></span>
                  {key !== 'holder.account_number' && <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" aria-label={`Use theirs: ${LABEL[key]}`} onClick={() => edits.set(key, key === 'holder.billing_number' ? phone(theirs) : theirs)}>Use it</button>}</li>
              ))}</ul>
              <p className="ph-hint">“Use it” fills in one field below, for you to save. “Use the whole record” saves all of it at once, the account number too.</p>
              <button type="button" className="ph-btn ph-btn-secondary" disabled={one.busy !== null} onClick={() => void useAll()}>{one.busy === 'ask' ? 'Saving…' : 'Use the whole record'}</button>
            </>
          )}
        </div>
      ) : <p>The old provider answered. {record.detail}</p>)}
      {record.state !== 'asked' && record.state !== 'got' && (
        <>
          {record.state === 'none' && <p className="ph-hint">Some providers answer with what they have on record. That is the surest way to get every letter right.</p>}
          <label className="ph-check"><input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /> The customer agreed that Photon may ask for it.</label>
          <div className="ph-actions">
            <button type="button" className="ph-btn ph-btn-secondary" disabled={!agreed || unsaved || one.busy !== null} aria-describedby={unsaved ? 'pv-tr-ask-why' : undefined} onClick={() => void ask()}>
              {one.busy === 'ask' ? 'Asking…' : button}</button>
            {unsaved && <span className="ph-hint" id="pv-tr-ask-why">Save your changes first.</span>}
          </div>
        </>
      )}
      <Outcome one={one} place="ask" />
    </div>
  )
}

/** The same once nothing can be changed any more; a refusal still stands beside what it is about. */
function ReadOnly({ desk }: { desk: Desk }) {
  const { t } = desk
  const { holder: h, scope } = t
  const line = [[h.address.street, h.address.unit].filter(Boolean).join(', '), h.address.city, [h.address.state, h.address.zip].filter(Boolean).join(' ')].filter(Boolean).join(', ')
  const rows: [string, string, string][] = [
    ['holder.name', LABEL['holder.name'], h.name], ['holder.signer', LABEL['holder.signer'], h.signer], ['holder.billing_number', LABEL['holder.billing_number'], h.billing_number && phone(h.billing_number)],
    // Both are deleted once the transfer is over: "not set" would say something else.
    ...(isOver(t.state) ? [] : [['holder.account_number', LABEL['holder.account_number'], describe(h.account_number)], ['holder.pin', LABEL['holder.pin'], describe(h.pin)]] as [string, string, string][]), ['holder.address', 'Address', line],
    ['scope', LABEL['scope.type'], scope.type === 'full' ? 'All numbers of the account' : scope.type === null ? '' : `Only ${t.numbers.length === 1 ? 'this number' : 'these numbers'}${scope.rest === 'disconnect' ? '. The old provider ends the others' : '. The others stay'}${scope.new_billing_number ? `, with ${phone(scope.new_billing_number)} as the new main billing number` : ''}.`],
  ]
  return (
    <dl className="ph-kv pv-tr-kv">{rows.map(([key, label, value]) => (
      <div key={key} id={idOf(key === 'holder.address' ? 'holder.address.street' : key === 'scope' ? 'scope.type' : key)} tabIndex={-1}>
        <dt>{label}</dt><dd>{value || '—'}<Refusals id={`${idOf(key)}-refused`} list={problemsAt(t, { fix: key })} /></dd>
      </div>
    ))}</dl>
  )
}
const describe = (s: { set: boolean; ends_in?: string }) => (s.set ? `Set${s.ends_in ? `, ends in ${s.ends_in}` : ''}` : 'Not set')
