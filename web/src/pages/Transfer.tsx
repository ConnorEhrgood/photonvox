import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { NUMBER_TRANSFERS, type OfferedDay, type Transfer, type TransferState } from '../api/transfers'
import { useAuth } from '../auth/AuthContext'
import { orgPath } from '../auth/TenantContext'
import { type Desk, goTo, once, Outcome, problemsAt, Reason, Refusals, SaveBar, savedOnlyHere, TellAgain, Theirs } from '../components/TransferBits'
import { NumberList } from '../components/NumberList'
import { TransferPapers } from '../components/TransferPapers'
import { TransferRecord } from '../components/TransferRecord'
import { ErrorText, LoadFailed, Loading, Modal, PageHeader, StatusBadge } from '../components/ui'
import { ago, plural } from '../lib/format'
import {
  ADDRESS_FIELDS, apart, canTellAgain, dateWords, dayAgain, dayAndZone, dayWords, DONT_CANCEL, errorOf, fieldsOf, hasWords, headline, idOf, isChangedMeanwhile, isGone, isOver, NOTE_MOST, numbersWords, placeOf, plainly, SECRETS, stateOf, unsure, waitsForUs, withoutSecrets, words, zoneWords, type FieldKey,
} from '../lib/transfers'
import { useEdits } from '../lib/useEdits'
import { useLoad } from '../lib/useLoad'
import { useOneAtATime, useTransfer } from '../lib/useTransfer'
import { useZone } from '../lib/useZone'
import { NotForYou } from './Hubs'
import { toE164 } from './Numbers'
import '../transfers.css'

export const LIST = '/platform/transfers'
export const ADMIN_ONLY = 'Only a platform administrator can send or cancel a transfer. Ask one to do it.'

/** One transfer (docs/PORTING.md): where it stands and the day, what is missing or refused with the way to it, then the five steps, the checklist and the messages with Telnyx. */
export function TransferPage() {
  const { id = '' } = useParams()
  const { me } = useAuth()
  return me?.features?.includes(NUMBER_TRANSFERS) ? <One key={id} id={id} /> : <NotForYou />
}

const NOTHING: Record<FieldKey, string> = fieldsOf({ holder: { address: {} }, scope: {}, day: {} } as Transfer)
/** Of these the page only ever knows that they are set. */
const hidden = (k: FieldKey) => (SECRETS as readonly string[]).includes(k)
/** What a field holds once it is stored. */
const norm = (k: FieldKey, v: string): string => (k === 'holder.billing_number' || k === 'scope.new_billing_number' ? toE164(v) : v.trim())

function One({ id }: { id: string }) {
  const { api } = useAuth()
  const { t, error, path, read, look, change } = useTransfer(api, id)
  const tz = useZone(t?.tenant_id)
  const stored = useMemo(() => (t ? fieldsOf(t) : NOTHING), [t])
  const edits = useEdits<FieldKey>(stored, norm, { session: api, page: path, version: t?.version ?? '', hidden })
  const one = useOneAtATime((text) => withoutSecrets(text, SECRETS.map(edits.typed)))

  // Closing the tab asks first while something typed isn't saved.
  const unsaved = edits.changed.length > 0
  useEffect(() => {
    if (!unsaved) return
    const ask = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [unsaved])
  // A file dropped beside its place would open in this tab, and the page with everything typed would be gone.
  useEffect(() => {
    const hold = (e: Event) => e.preventDefault()
    window.addEventListener('dragover', hold); window.addEventListener('drop', hold)
    return () => { window.removeEventListener('dragover', hold); window.removeEventListener('drop', hold) }
  }, [])

  const patch = useCallback(async (body: Record<string, unknown>, basedOn: string) => {
    const after = await change((p) => api.patch(p, { ...body, based_on: basedOn }))
    if (after) edits.own(basedOn, after.version)
    return after
  }, [api, change, edits])

  const save = useCallback((place: string, keys: readonly FieldKey[]) => { let tries = 3; return one.run(place, async function once(): Promise<string | { bad: true; text: string }> {
    // Read first: what somebody else changed since this person began isn't written over, and what they changed elsewhere goes along.
    const was = await read()
    const fresh = fieldsOf(was)
    const mine = keys.filter((k) => { const typed = edits.typed(k); return typed !== undefined && norm(k, typed) !== fresh[k] })
    if (!mine.length) return 'Saved.'
    const clash = edits.against(fresh, was.version, mine)
    if (clash.length) {
      window.setTimeout(() => goTo(idOf(clash[0])), 0)
      throw new Error('Not saved: somebody else changed the same thing meanwhile. Choose which one to keep, then save again.')
    }
    const sent = Object.fromEntries(mine.map((k) => [k, edits.typed(k)!])) as Partial<Record<FieldKey, string>>
    let after
    try { after = await patch(bodyOf(sent, fresh), was.version) } catch (e) {
      if (isChangedMeanwhile(e) && --tries) return once()          // somebody saved in this very moment: the same questions once more
      const now = unsure(e) ? await look() : null
      if (!now || now.version === was.version) throw e
      // Only the answer was lost. (Of an account number or a PIN that can't be seen: they stay typed, and the next press settles it.)
      edits.own(was.version, now.version)
      if (!mine.every((k) => norm(k, sent[k]!) === fieldsOf(now)[k])) throw e
      after = now
    }
    if (after) edits.saved(sent)
    if (!after) return { bad: true, text: 'Saved. The page couldn’t be read again just now: it catches up by itself.' }
    if (after.error && place !== 'note') return savedOnlyHere(after.error)          // (Telnyx isn't told the note: an error that stands is about something else)
    return after.submitted_at && after.can.edit ? 'Saved. Send it again once everything is corrected.' : 'Saved.'
  }) }, [one, read, look, patch, edits])

  if (!t) {
    if (error && isGone(error)) return <><PageHeader title="No such transfer" /><p>It may have been canceled as a draft, or the address is wrong.</p><Link className="ph-btn ph-btn-secondary" to={LIST}>All transfers</Link></>
    return error ? <LoadFailed title="Transfer" error={words(error)} retry={() => void look()} /> : <><PageHeader title="Transfer" /><Loading what="the transfer" /></>
  }
  const desk: Desk = { t, api, tz, edits, one, look, change, patch, save }
  return (
    <div className="pv-tr">
      <PageHeader title={`${plural(t.numbers.length, 'number')} for ${t.organization}`}><Link className="ph-btn ph-btn-secondary" to={LIST}>All transfers</Link></PageHeader>
      <Standing desk={desk} failed={error} />
      {t.state === 'done' && <Checklist t={t} />}
      <Numbers t={t} tz={tz} />
      <TransferRecord desk={desk} />
      <TransferPapers desk={desk} />
      {!isOver(t.state) && <><Day desk={desk} /><SendIt desk={desk} /><Checklist t={t} /></>}
      <Messages desk={desk} />
      <Note desk={desk} />
    </div>
  )
}

/** What a save sends: only what was typed. The address and the scope go whole (their parts belong together), with what is stored now for the parts nobody typed here. */
export function bodyOf(sent: Partial<Record<FieldKey, string>>, fresh: Record<FieldKey, string>): Record<string, unknown> {
  const at = (k: FieldKey) => norm(k, sent[k] ?? fresh[k])
  const keys = Object.keys(sent) as FieldKey[]
  const holder: Record<string, unknown> = Object.fromEntries((['holder.name', 'holder.signer', 'holder.billing_number', ...SECRETS] as const).filter((k) => keys.includes(k)).map((k) => [k.slice('holder.'.length), at(k)]))
  if (keys.some((k) => k.startsWith('holder.address.'))) holder.address = Object.fromEntries(ADDRESS_FIELDS.map((k) => [k, at(`holder.address.${k}`)]))
  const partial = at('scope.type') === 'partial'
  const rest = at('scope.rest') || 'keep'
  return {
    ...(Object.keys(holder).length ? { holder } : {}),
    ...(keys.some((k) => k.startsWith('scope.')) ? { scope: { type: at('scope.type') || null, rest: partial ? rest : null, new_billing_number: partial && rest === 'keep' ? at('scope.new_billing_number') : '' } } : {}),
    ...(keys.includes('day') ? { day: at('day') || null } : {}),
    ...(keys.includes('note') ? { note: at('note') } : {}),
  }
}

/** The top of the page: one sentence, the day, the warning that stays until the end, and what has to be done. */
function Standing({ desk, failed }: { desk: Desk; failed: unknown }) {
  const { t, tz, one, look, change } = desk
  const { tone, label } = stateOf(t.state)
  const problems = once(t.orders.flatMap((o) => o.problems))
  const strange = t.state === 'attention' && !problems.length
  const [checked, setChecked] = useState(false)
  const refresh = () => one.run('refresh', async () => { await change((p) => desk.api.post(`${p}/refresh`)); setChecked(true); return null })
  const { wished, confirmed } = t.day
  const some = (...states: TransferState[]) => t.numbers.some((n) => states.includes(n.state))
  const rest = some('draft', 'waiting', 'attention') && some('confirmed', 'moving', 'done')          // the wish is only about those that have no day yet
  return (
    <section className={`ph-card ph-edge ph-edge-${tone} pv-tr-top`} aria-label="Where it stands">
      <p><StatusBadge tone={tone}>{label}</StatusBadge></p>
      <p className="pv-tr-headline" role="status">{headline(t, tz)}</p>
      <Apart t={t} tz={tz} />
      {!confirmed && wished && !isOver(t.state) && t.state !== 'canceling' && <p>{rest ? 'For the rest, you asked' : 'You asked'} for {dayAndZone(wished, tz)}. <strong>That is a wish until the old provider confirms a day.</strong></p>}
      {confirmed && t.state === 'attention' && <p>The day was to be {dayAndZone(confirmed, tz)}. It can change now.</p>}
      {t.ends_on && !isOver(t.state) && <p>{t.state === 'draft' ? `A transfer that isn’t sent by ${dateWords(t.ends_on)} is deleted.` : `If nothing is corrected by ${dateWords(t.ends_on)}, Telnyx ends the transfer.`}</p>}
      {!isOver(t.state) && <p className="pv-tr-warning"><strong>{DONT_CANCEL}</strong></p>}
      {t.state === 'done' && <p>A number that has moved can be shown on calls now: choose it as a site’s caller ID in the customer’s phone system. For 911, first register the number under <Link to="/platform/numbers">Number stock</Link>, then choose it as the site’s 911 number. Then publish. Nothing does that by itself.</p>}
      {t.state === 'canceled' && <p>{t.numbers.length === 1 ? 'If it is in the customer’s phone system, take it out: calls to it don’t come here.' : 'If they are in the customer’s phone system, take them out: calls to them don’t come here.'}</p>}
      {errorOf(t) && <><ErrorText>{errorOf(t)}</ErrorText><TellAgain desk={desk} place="refresh" />
        {!canTellAgain(t) && dayAgain(t) && <p><button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => goTo(idOf('day'))}>Go to the day</button></p>}</>}
      {problems.length > 0 && (
        <Todo title="To correct" list={problems.map((p) => {
          const parts = t.orders.length > 1 ? t.orders.filter((o) => o.problems.some((q) => q.code === p.code && q.text === p.text)) : []
          const place = placeOf(p.fix, p.paper)
          return { text: <>{place && !plainly(p.code) && <strong>{place.words.replace(/^./, (c) => c.toUpperCase())}. </strong>}<Reason problem={p} />{parts.length > 0 && <span className="ph-hint"> For {numbersWords(t.numbers.filter((n) => parts.some((o) => o.id === n.order_id)).map((n) => n.number))}.</span>}</>, place, key: `${p.code} ${p.text} ${p.fix} ${p.paper}` }
        })} />
      )}
      {strange && <p>Telnyx says: “{t.orders.map((o) => o.telnyx_status).filter(Boolean).join('”, “') || 'nothing more'}”. Ask them in a message below.</p>}
      {t.missing.length > 0 && !isOver(t.state) && <Todo title="Still missing" list={t.missing.map((m) => ({ key: m.what + m.text, text: m.text, place: placeOf(m.what) }))} />}
      <div className="ph-actions pv-tr-read">
        {!isOver(t.state) && <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" disabled={one.busy !== null} onClick={() => void refresh()}>{one.busy === 'refresh' ? 'Asking Telnyx…' : 'Ask Telnyx now'}</button>}
        <span className="ph-hint">{t.checked_at ? `Last word from Telnyx: ${ago(t.checked_at)}.` : t.orders.length ? 'Telnyx has this draft.' : 'Nothing heard from Telnyx yet.'}{checked && !one.busy && ' Up to date.'}</span>
      </div>
      <Outcome one={one} place="refresh" />
      {failed != null && <div><ErrorText>This page couldn’t be read again: {words(failed)} What you typed is still here.</ErrorText><button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => void look()}>Try again</button></div>}
    </section>
  )
}

/** The numbers that stand elsewhere than the sentence above says. Whoever reads only the top still learns that some of them move next week, or that one stayed behind. */
function Apart({ t, tz }: { t: Transfer; tz: string }) {
  const groups = apart(t)
  if (!groups.length) return null
  return (
    <ul className="pv-plain pv-tr-apart">
      {groups.map(({ state, day, numbers }) => (
        <li key={numbers[0]}><StatusBadge tone={stateOf(state).tone}>{stateOf(state).label}</StatusBadge> {numbersWords(numbers)}{day && ` ${numbers.length === 1 ? 'moves' : 'move'} on ${dayAndZone(day, tz)}`}
          {t.state === 'done' && <strong> {numbers.length === 1 ? 'It is' : 'They are'} lost if the customer cancels the old service.</strong>}</li>
      ))}
    </ul>
  )
}

function Todo({ title, list }: { title: string; list: { key: string; text: ReactNode; place: { id: string; words: string } | null }[] }) {
  return (
    <div className="pv-tr-todo">
      <h2>{title}</h2>
      <ul className="pv-plain">
        {list.map(({ key, text, place }) => (
          <li key={key}><span>{text}</span>{place && <button type="button" className="ph-btn ph-btn-secondary ph-btn-sm" onClick={() => goTo(place.id)}>Go to {place.words}</button>}</li>
        ))}
      </ul>
    </div>
  )
}

const ORDER: TransferState[] = ['attention', 'moving', 'canceling', 'waiting', 'confirmed', 'draft', 'done', 'canceled']

/** Step 1: the numbers, by state once they differ, and Telnyx's parts of the transfer with a day of their own. */
function Numbers({ t, tz }: { t: Transfer; tz: string }) {
  const states = [...new Set(t.numbers.map((n) => n.state))].sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-numbers">
      <h2 id="pv-tr-h-numbers">1. Numbers</h2>
      {t.orders.length > 1 ? (
        <>
          <p className="ph-hint">Telnyx made {t.orders.length} parts of this transfer, by old provider and area. Each can move on a day of its own.</p>
          <ul className="pv-plain pv-tr-parts">
            {t.orders.map((o, i) => (
              <li key={o.id} className={`ph-edge ph-edge-${stateOf(o.state).tone}`}>
                <p><strong>Part {i + 1}</strong> <StatusBadge tone={stateOf(o.state).tone}>{stateOf(o.state).label}</StatusBadge>{o.confirmed && !isOver(o.state) && <> {dayAndZone(o.confirmed, tz)}</>}</p>
                <NumberList numbers={t.numbers.filter((n) => n.order_id === o.id).map((n) => n.number)} />
              </li>
            ))}
          </ul>
          <NumberList numbers={t.numbers.filter((n) => !t.orders.some((o) => o.id === n.order_id)).map((n) => n.number)} />
        </>
      ) : states.map((s) => (
        <div key={s}>
          {states.length > 1 && <p><StatusBadge tone={stateOf(s).tone}>{stateOf(s).label}</StatusBadge></p>}
          <NumberList numbers={t.numbers.filter((n) => n.state === s).map((n) => n.number)} />
        </div>
      ))}
    </section>
  )
}

/** Step 4: only the days Telnyx offers. A day is asked for, never promised. */
function Day({ desk }: { desk: Desk }) {
  const { t, tz, edits } = desk
  const { confirmed, wished, change_until: until } = t.day
  const refused = problemsAt(t, { fix: 'day' })
  const id = idOf('day')
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-day">
      <h2 id="pv-tr-h-day">4. The day</h2>
      {confirmed && <p><StatusBadge tone="ok">Confirmed</StatusBadge> {dayAndZone(confirmed, tz)}</p>}
      {!confirmed && apart(t).filter((g) => g.day).map((g) => <p key={g.day}><StatusBadge tone="ok">Confirmed</StatusBadge> {dayAndZone(g.day!, tz)}, for {numbersWords(g.numbers)}</p>)}
      {!confirmed && wished && <p><StatusBadge tone="info">Asked for</StatusBadge> {dayAndZone(wished, tz)}. Not confirmed yet.</p>}
      {!confirmed && !wished && !t.can.edit_day && t.orders.length > 0 && <p>No day was asked for.</p>}
      {t.can.edit_day ? (
        <>
          <p className="ph-hint">The numbers move by themselves, Monday to Friday. A simple transfer takes about 7 business days, any other 15 or more. The old provider has the last word on the day.</p>
          {confirmed && until && <p className="ph-hint">You can ask for another day until {dayAndZone(until, tz)}.</p>}
          <Refusals id={`${id}-refused`} list={refused} />
          <DayChoice desk={desk} refused={refused.length > 0} />
        </>
      ) : (
        <div id={id} tabIndex={-1}>
          <p className="ph-hint">{t.orders.length ? 'The day can’t be changed now.' : 'Telnyx offers its days once it has this transfer.'}{until ? ` That was possible until ${dayAndZone(until, tz)}.` : ''}</p>
          <Refusals id={`${id}-refused`} list={refused} />
        </div>
      )}
      {edits.theirs.day !== undefined && <Theirs desk={desk} k="day" label="Day" theirs={edits.theirs.day} say={(v) => dayAndZone(v, tz)} />}
    </section>
  )
}

function DayChoice({ desk, refused }: { desk: Desk; refused: boolean }) {
  const { t, tz, api, edits } = desk
  const id = idOf('day')
  // Asked for again once the numbers are parted differently: each old provider has days of its own.
  const days = useLoad(() => api.get<OfferedDay[]>(`${LIST}/${t.id}/days`), [api, t.id, t.orders.length])
  // "Telnyx doesn't offer that day": then the list here is an old one.
  const { one } = desk
  const { said } = one
  const askAgain = () => one.run('day', async () => {
    const after = await desk.patch({ day: t.day.wished }, t.version)
    return after?.error ? savedOnlyHere(after.error) : 'Asked for again. It counts once the old provider confirms it.'
  })
  const { reload } = days
  useEffect(() => { if (said?.bad && (said.place === 'day' || said.place === 'send')) void reload() }, [said, reload])
  const value = edits.value('day')
  const offered = days.data ?? []
  const same = offered.find((d) => new Date(d.from).getTime() === new Date(value).getTime())
  if (days.error && !days.data) return <div id={id} tabIndex={-1}><ErrorText>The days Telnyx offers couldn’t be read: {days.error}</ErrorText><button type="button" className="ph-btn ph-btn-secondary" disabled={days.loading} onClick={() => void days.reload()}>Try again</button></div>
  if (!days.data) return <div id={id} tabIndex={-1}><Loading what="the days Telnyx offers" /></div>
  if (!offered.length) return <div id={id} tabIndex={-1}><p>Telnyx offers no days yet. Fill in the record first, then look again.</p><button type="button" className="ph-btn ph-btn-secondary" disabled={days.loading} onClick={() => void days.reload()}>Look again</button></div>
  return (
    <>
      <div className="ph-field"><label htmlFor={id}>Day to ask for ({zoneWords(value || offered[0].from, tz)})</label>
        <select id={id} className="ph-input" value={same?.from ?? value} aria-invalid={refused || undefined} aria-describedby={refused ? `${id}-refused` : undefined} onChange={(e) => edits.set('day', e.target.value)}>
          <option value="">Choose…</option>
          {value && !same && <option value={value}>Not offered any more: {dayWords(value, tz)}</option>}
          {offered.map((d) => <option key={d.from} value={d.from}>{dayWords(d.from, tz)}</option>)}
        </select></div>
      <SaveBar desk={desk} place="day" keys={['day']}>{same && dayAgain(t) && <button type="button" className="ph-btn ph-btn-secondary" disabled={one.busy !== null} onClick={() => void askAgain()}>Ask for this day again</button>}</SaveBar>
    </>
  )
}

const UNDER_WAY: TransferState[] = ['waiting', 'confirmed', 'moving', 'done']
/** What came of a sending whose answer was lost, or that somebody else was quicker with: the parts that waited for us say it. The whole can be "waiting" all along while one part is refused again. */
function wentOut(was: Transfer, now: Transfer): 'all' | 'some' | 'none' {
  const parts = was.orders.filter(waitsForUs).map((o) => now.orders.find((x) => x.id === o.id))
  const out = parts.filter((o) => o && !waitsForUs(o) && UNDER_WAY.includes(o.state)).length
  return out === 0 ? 'none' : out === parts.length ? 'all' : 'some'
}
/** How many of its numbers don't come here after all. */
const calledOff = (t: Transfer): number => t.numbers.filter((n) => n.state === 'canceling' || n.state === 'canceled').length
const UNCLEAR = 'It isn’t clear yet what came of the last try. Wait until the page has been read again.'

/** Step 5: sending and canceling, for a platform administrator, each after a dialog that says what happens. */
function SendIt({ desk }: { desk: Desk }) {
  const { t, tz, one, edits, change, look, api } = desk
  const { me } = useAuth()
  const admin = me?.is_platform_admin === true
  const [asking, setAsking] = useState<'send' | 'cancel' | null>(null)
  const [unclear, setUnclear] = useState(false)              // no answer came and the page couldn't be read again: nobody presses twice on a guess
  useEffect(() => { if (unclear) { setUnclear(false); one.hush() } }, [t])          // eslint-disable-line react-hooks/exhaustive-deps -- read again: the page says now what is true
  const again = t.state !== 'draft'
  // One part can wait for us while another moves already: then the whole is "moving", and there is still something to correct and send.
  const sendable = t.state === 'draft' || t.state === 'attention' || t.can.submit || t.can.edit
  const unsaved = edits.changed.some((k) => k !== 'note')
  const whyNotSend = !admin ? ADMIN_ONLY : unsaved ? 'Save your changes first, or undo them.' : unclear ? UNCLEAR
    : t.can.submit ? null : t.can.why_not_submit || 'It can’t be sent now.'
  const whyNotCancel = !admin ? ADMIN_ONLY : unclear ? UNCLEAR : t.can.cancel ? null : t.can.why_not_cancel || 'It can’t be canceled now.'
  const go = (what: 'send' | 'cancel') => one.run('send', async () => {
    const was = t
    const done = what === 'send' ? 'Sent. The old provider has to confirm a day now.' : 'Canceled, as far as Photon can. The top of the page says where it stands.'
    try {
      const after = await change((p) => api.post(`${p}/${what === 'send' ? 'submit' : 'cancel'}?confirm=${was.numbers.length}`))
      setAsking(null)
      if (!after) setUnclear(true)
      return after?.error ? { bad: true, text: after.error } : done
    } catch (e) {
      const now = await look()
      // The answer was lost, or somebody else was quicker: the transfer says whether it was done.
      const went = !now ? 'none' : what === 'send' ? wentOut(was, now) : calledOff(now) > calledOff(was) ? 'all' : 'none'
      if (went !== 'none') { setAsking(null); return went === 'all' ? done : { bad: true, text: now?.error || 'Only a part of it was sent. The top of the page says where it stands.' } }
      if (!unsure(e)) throw e
      if (!now) setUnclear(true)
      if (now && hasWords(e)) throw e
      const did = what === 'send' ? 'sent' : 'canceled'
      throw new Error(`${words(e)} ${now ? `As far as PhotonVox knows, the transfer isn’t ${did}. Try again in a minute.` : `So it isn’t clear whether the transfer was ${did}.`}`, { cause: e })
    }
  })
  const busy = one.busy === 'send'
  const close = () => { setAsking(null) }
  // Only the parts that wait for us are sent; the others go on as they are.
  const waiting = t.orders.filter(waitsForUs).map((o) => o.id)
  const goes = waiting.length ? t.numbers.filter((n) => n.order_id !== null && waiting.includes(n.order_id)).length : t.numbers.length
  const numbers = plural(goes, 'number')
  const moved = t.numbers.filter((n) => n.state === 'done').length
  const left = t.numbers.filter((n) => !isOver(n.state)).length
  const open = t.checklist.filter((c) => !c.ok)
  // It can stop being possible while the dialog is open: somebody else was quicker, and the page read it.
  const blocked = asking === 'send' ? whyNotSend : asking === 'cancel' ? whyNotCancel : null
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-send">
      <h2 id="pv-tr-h-send">5. {!again ? 'Send it' : sendable ? 'Send it again' : 'Sent'}</h2>
      {t.submitted_at && <p>Sent {dateWords(t.submitted_at)}.{sendable ? ' Correct what was refused, save it, then send it again.' : ''}</p>}
      {sendable && (
        <div className="pv-tr-act">
          <button type="button" className="ph-btn" disabled={whyNotSend !== null || one.busy !== null} aria-describedby={whyNotSend ? 'pv-tr-why-send' : undefined} onClick={() => { one.hush(); setAsking('send') }}>{again ? 'Send it again' : 'Send to the old provider'}</button>
          {whyNotSend && <span className="ph-hint" id="pv-tr-why-send">{whyNotSend}</span>}
        </div>
      )}
      <div className="pv-tr-act">
        <button type="button" className="ph-btn ph-btn-danger" disabled={whyNotCancel !== null || one.busy !== null} aria-describedby={whyNotCancel ? 'pv-tr-why-cancel' : undefined} onClick={() => { one.hush(); setAsking('cancel') }}>Cancel the transfer</button>
        {whyNotCancel && whyNotCancel !== (sendable ? whyNotSend : null) && <span className="ph-hint" id="pv-tr-why-cancel">{whyNotCancel}</span>}
        {whyNotCancel && whyNotCancel === (sendable ? whyNotSend : null) && <span className="ph-sr-only" id="pv-tr-why-cancel">{whyNotCancel}</span>}
        {!whyNotCancel && t.day.cancel_until && <span className="ph-hint">Possible until {dayAndZone(t.day.cancel_until, tz)}. After that only Telnyx can stop it, by phone.</span>}
      </div>
      <div data-return-focus tabIndex={-1}>{!asking && <Outcome one={one} place="send" />}</div>
      {asking && (
        <Modal title={asking === 'cancel' ? 'Cancel this transfer?' : again ? 'Send it again?' : 'Send this transfer?'} onClose={close}>
          {asking === 'send' ? (
            <>
              <p>Telnyx asks the old provider to hand over {numbers} of {t.organization}.</p>
              <p>{goes < t.numbers.length ? 'The other numbers go on as they are.' : 'Nothing moves today, and calls go on as before.'} The old provider first compares the record and then confirms a day.</p>
              {t.day.wished && <p>You asked for {dayAndZone(t.day.wished, tz)}. That is a wish until they confirm it.</p>}
              {open.length > 0 && <><p>Not needed for sending, but it has to be right before the day:</p><ul className="pv-tr-open">{open.map((c) => <li key={c.key + c.text}>{c.text}</li>)}</ul></>}
              <p><strong>{DONT_CANCEL}</strong></p>
            </>
          ) : (
            <>
              <p>{moved ? `${plural(moved, 'number')} moved already and stay${moved === 1 ? 's' : ''} here. ` : ''}{left === 1 ? `The ${moved ? 'other one' : 'number'} stays` : `The ${moved ? `other ${left}` : plural(left, 'number')} stay`} with the old provider and {left === 1 ? 'goes' : 'go'} on working there.</p>
              {t.state === 'draft' ? <p>The old provider wasn’t asked yet, so nobody notices.</p> : <p>The old provider was asked already. It counts once Telnyx says that it is canceled, and this page shows it.</p>}
              <p>This can’t be taken back. To move the numbers later, start a new transfer. If they are in the customer’s phone system here, take them out of it.</p>
            </>
          )}
          <Outcome one={one} place="send" />
          {blocked && !busy && <p className="ph-error">{blocked}</p>}
          <div className="ph-modal-footer">
            <button type="button" className="ph-btn ph-btn-secondary" onClick={close}>{asking === 'send' ? 'Not yet' : 'Keep the transfer'}</button>
            <button type="button" className={`ph-btn${asking === 'cancel' ? ' ph-btn-danger' : ''}`} disabled={one.busy !== null || blocked !== null} onClick={() => void go(asking)}>{busy ? (asking === 'send' ? 'Sending…' : 'Canceling…') : asking === 'send' ? `Send ${numbers}` : 'Yes, cancel it'}</button>
          </div>
        </Modal>
      )}
    </section>
  )
}

/** What has to be right before the day: each line checked by PhotonVox, with the page where it is put right. Once the numbers have moved, only what still keeps calls from ringing. */
function Checklist({ t }: { t: Transfer }) {
  const { me } = useAuth()
  const org = me?.tenants.find((x) => x.id === t.tenant_id)
  const moved = t.state === 'done'
  const lines = moved ? t.checklist.filter((c) => !c.ok && (c.key === 'rings' || c.key === 'gateway')) : t.checklist
  if (!lines.length) return null
  const link = (to: string | null | undefined) => {
    if (to === 'upstreams') return <Link to="/platform/upstreams">Go to Upstreams</Link>
    if (to === 'papers') return <button type="button" className="ph-link-button" onClick={() => goTo(idOf('papers.letter'))}>Go to the papers</button>
    if (!org || (to !== 'numbers' && to !== '911')) return null
    return to === 'numbers' ? <Link to={`${orgPath(org)}/numbers`}>Go to their numbers</Link> : <Link to={`${orgPath(org)}/sites`}>Go to their sites</Link>
  }
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-check">
      <h2 id="pv-tr-h-check">{moved ? 'Calls don’t ring yet' : 'Ready for the day?'}</h2>
      <p className="ph-hint">{moved ? 'The numbers are here, so calls to them come here already.' : 'Calls come here from the first minute.'} PhotonVox checks these lines by itself.</p>
      <ul className="pv-plain pv-tr-check">
        {lines.map((c) => <li key={c.key + c.text}><StatusBadge tone={c.ok ? 'ok' : moved ? 'error' : 'warning'}>{c.ok ? 'Right' : 'Not yet'}</StatusBadge><span>{c.text} {!c.ok && link(c.link)}</span></li>)}
      </ul>
    </section>
  )
}

/** The messages with the people at Telnyx who handle transfers. */
function Messages({ desk }: { desk: Desk }) {
  const { t, one, api, change, look } = desk
  const [text, setText] = useState('')
  const keys = t.orders.map((o) => o.support_key).filter(Boolean)
  const send = () => one.run('message', async () => {
    const mine = text.trim()
    const before = t.comments
    try { await change((p) => api.post(`${p}/comments`, { text: mine })) } catch (e) {
      const now = unsure(e) ? await look() : null
      if (!now?.comments.some((c) => c.from !== 'telnyx' && c.text === mine && !before.some((b) => b.at === c.at && b.text === c.text))) throw e
    }
    setText('')
    return 'Sent to Telnyx.'
  })
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-messages">
      <h2 id="pv-tr-h-messages">Messages with Telnyx</h2>
      {t.comments.length === 0 && <p className="ph-hint">None yet.</p>}
      {t.comments.length > 0 && (
        <ol className="pv-plain pv-tr-messages">
          {t.comments.map((c, i) => <li key={`${c.at} ${i}`}><p className="ph-hint"><strong>{c.from === 'telnyx' ? 'Telnyx' : 'Photon'}</strong>{c.at && ', '}{c.at && new Date(c.at).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</p><p>{c.text}</p></li>)}
        </ol>
      )}
      {!isOver(t.state) && (
        <>
          <div className="ph-field"><label htmlFor="pv-tr-message">Write to Telnyx’s team</label>
            <textarea id="pv-tr-message" className="ph-input" rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} aria-describedby="pv-tr-message-hint" />
            <small className="ph-hint" id="pv-tr-message-hint">Don’t write the account number or the PIN here. The customer doesn’t see these messages.</small></div>
          <div className="ph-actions pv-tr-save"><button type="button" className="ph-btn ph-btn-secondary" disabled={!text.trim() || one.busy !== null} onClick={() => void send()}>{one.busy === 'message' ? 'Sending…' : 'Send the message'}</button></div>
          <Outcome one={one} place="message" />
        </>
      )}
      {keys.length > 0 && <p className="ph-hint">On the phone with Telnyx, give {keys.length === 1 ? 'this key' : 'these keys, one for each part'}: {keys.join(', ')}</p>}
    </section>
  )
}

/** Photon's own note, and who started it. */
function Note({ desk }: { desk: Desk }) {
  const { t, edits } = desk
  const id = idOf('note')
  return (
    <section className="ph-card" aria-labelledby="pv-tr-h-note">
      <h2 id="pv-tr-h-note">Note</h2>
      {isOver(t.state) ? <p>{t.note || <span className="ph-hint">None.</span>}</p> : <>
        <div className="ph-field"><label htmlFor={id}>For Photon’s staff only</label>
          <input id={id} className="ph-input" maxLength={NOTE_MOST} autoComplete="off" value={edits.value('note')} onChange={(e) => edits.set('note', e.target.value)} />
          {edits.theirs.note !== undefined && <Theirs desk={desk} k="note" label="Note" theirs={edits.theirs.note} />}</div>
        <SaveBar desk={desk} place="note" keys={['note']} />
      </>}
      <p className="ph-hint">Started {dateWords(t.created_at)}{t.created_by ? ` by ${t.created_by}` : ''}.</p>
    </section>
  )
}
