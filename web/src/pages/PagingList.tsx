import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import type { PagingList, PhoneCard } from '../api/types'
import { ErrorText, Loading, Modal, StatusBadge } from '../components/ui'
import { ago } from '../lib/format'

/** A Grandstream GSC35xx paging speaker (GSC3516, GSC3506 ...): the only phones with an allow list to manage here. */
export const isPagingSpeaker = (p: Pick<PhoneCard, 'model'>) => (p.model ?? '').toUpperCase().startsWith('GSC35')

export const BLOCKED_WORDS = 'Anyone not on this list is blocked.'
export const SAVED_WORDS = 'Saved and sent to the speaker. It can take a minute or two to apply.'
export const NOBODY_WORDS = 'Nobody can page this speaker yet.'
export const CANNOT_READ_WORDS = 'PhotonVox cannot read the speaker\'s current list. Saving replaces it with this one.'
export const EMPTY_ASK = 'Nobody will be able to page this speaker. Save anyway?'
export const NUMBER_HINT = '2 to 15 digits, or a star code like *72'
export const NUMBER_WORDS = 'That is not a number the speaker can match. Use 2 to 15 digits, with a + in front if you like, or a star code such as *72.'
export const NOT_AUTOMATIC = 'New people are not added automatically. Open this list after you add someone.'
export const NOT_IN_SYSTEM = 'Not in the phone system'
export const CLOSE_ASK = 'You have changes that are not saved. Close without saving?'
const DEFAULT_MAX = 150
const MAX_NAME = 64                                            // the longest name the speaker's list takes (a person's name can be up to 100)
const NUMBER = /^(\+?[0-9]{2,15}|\*[0-9]{1,14})$/              // the same rule as the server's (api/app/phones/paging.py)

type Row = { number: string; name: string }

/** A name as the list holds it: cut to what fits (by letters, never through the middle of one). */
export const fit = (name: string) => Array.from(name ?? '').slice(0, MAX_NAME).join('').trim()

/** Why a typed number cannot go on the list, or '' when it can. */
export function numberProblem(raw: string, rows: Row[], max = DEFAULT_MAX): string {
  const n = raw.trim()
  if (!n) return 'Enter a number.'
  if (!NUMBER.test(n)) return NUMBER_WORDS
  if (rows.some((r) => r.number === n)) return 'That number is already on the list.'
  if (rows.length >= max) return `The list can hold up to ${max} numbers.`
  return ''
}

const same = (a: Row[], b: Row[]) => a.length === b.length && a.every((r, i) => r.number === b[i].number && r.name === b[i].name)

/** Who can page a speaker: its allow list (docs: the speaker answers a call only from a number on it and blocks every other), kept by PhotonVox and sent to the
 *  speaker through Grandstream. The default is the list: there is no option to let anyone page it. */
export function PagingListDialog({ phone, onClose }: { phone: PhoneCard; onClose: () => void }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const path = `/tenants/${current!.id}/phones/${phone.id}/paging`
  const [info, setInfo] = useState<PagingList | null>(null)
  const [rows, setRows] = useState<Row[]>([])
  const [saved, setSaved] = useState<Row[]>([])             // the list the server holds: what Save would change, and what Try again sends
  const [loadError, setLoadError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [rowError, setRowError] = useState<{ index: number; text: string } | null>(null)   // the server named a row it refused
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [justSaved, setJustSaved] = useState(false)
  const [person, setPerson] = useState('')
  const [number, setNumber] = useState('')
  const [name, setName] = useState('')
  const [problem, setProblem] = useState('')
  const [replaceOk, setReplaceOk] = useState(false)          // a speaker never sent to: the person has been told once that Save replaces what it holds
  const live = useRef(rows)
  live.current = rows

  useEffect(() => {
    let alive = true
    api.get<PagingList>(path).then((r) => {
      if (!alive) return
      setInfo(r); setRows(r.allow); setSaved(r.allow)
    }, (e) => { if (alive) setLoadError(e instanceof Error ? e.message : String(e)) })
    return () => { alive = false }
  }, [api, path])

  const max = info?.max ?? DEFAULT_MAX
  const people = info?.people ?? []
  const free = people.filter((p) => !rows.some((r) => r.number === p.extension))
  const known = new Set([...people.map((p) => p.extension), ...(info?.suggest ?? []).map((s) => s.number)])
  const draftOnly = new Set(people.filter((p) => p.draft_only).map((p) => p.extension))
  const suggest = (info?.suggest ?? []).filter((s) => !rows.some((r) => r.number === s.number))
  const dirty = !same(rows, saved)
  const over = rows.length > max
  const may = !!info?.can_edit && !busy                       // what the controls follow: the API's word, and nothing while a save is going
  const edit = (next: Row[], said = '') => { setRows(next); setJustSaved(false); setError(null); setRowError(null); setProblem(''); setNotice(said) }

  const room = () => Math.max(0, max - rows.length)
  const addMany = (who: { name: string; extension: string }[]) => {
    const take = who.slice(0, room())
    const left = who.length - take.length
    edit([...rows, ...take.map((p) => ({ number: p.extension, name: fit(p.name) }))],
      left > 0 ? `${take.length === 0 ? 'None' : `${take.length} of ${who.length}`} added: the list holds up to ${max} numbers, so ${left} ${left === 1 ? 'was' : 'were'} left out.` : '')
  }
  const addPerson = () => {
    const who = people.find((p) => p.extension === person)
    if (!who) return
    addMany([who]); setPerson('')
  }
  const addEveryone = () => addMany(free)
  const addSuggested = (s: { number: string; name: string }) => addMany([{ name: s.name, extension: s.number }])
  const addNumber = (e?: FormEvent) => {
    e?.preventDefault()
    if (!may) return
    const bad = numberProblem(number, rows, max)
    if (bad) { setProblem(bad); return }
    edit([...rows, { number: number.trim(), name: fit(name) }]); setNumber(''); setName('')
  }
  const remove = (n: string) => edit(rows.filter((r) => r.number !== n))

  const failed = (e: unknown) => {
    const at = e instanceof ApiError && typeof e.data?.index === 'number' ? e.data.index : null
    const text = e instanceof Error ? e.message : String(e)
    if (at !== null && at >= 0 && at < live.current.length) setRowError({ index: at, text })
    else setError(text)
  }
  const save = async () => {
    if (rows.length === 0 && saved.length > 0 && !window.confirm(EMPTY_ASK)) return
    if (info!.state === '' && !replaceOk) {
      if (!window.confirm(CANNOT_READ_WORDS + ' Save anyway?')) return
      setReplaceOk(true)
    }
    const sent = rows
    setBusy(true); setError(null); setRowError(null); setJustSaved(false)
    try {
      const r = await api.put<PagingList>(path, { allow: sent.map((x) => (x.name ? { number: x.number, name: x.name } : { number: x.number })) })
      setInfo(r); setSaved(r.allow)
      if (live.current === sent) setRows(r.allow)             // edits made while it was going are kept, not overwritten
      setJustSaved(r.state === 'pushed')
    } catch (e) { failed(e) } finally { setBusy(false) }
  }
  const again = async () => {
    setBusy(true); setError(null); setJustSaved(false)
    try {
      const r = await api.post<PagingList>(`${path}/push`)
      setInfo(r); setSaved(r.allow)
      setJustSaved(r.state === 'pushed')
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const close = () => { if (!dirty || window.confirm(CLOSE_ASK)) onClose() }

  const title = `Who can page ${phone.model || 'the speaker'}`
  const rowText = (r: Row, i: number) => (rowError?.index === i ? rowError.text : !NUMBER.test(r.number) ? NUMBER_WORDS : '')
  return (
    <Modal title={title} onClose={close} wide>
      <div className="pv-paging">
        <ErrorText>{loadError}</ErrorText>
        {!info && !loadError && <Loading what="the list" />}
        {info && !info.supported && <p className="ph-hint">This phone has no list of who can page it to manage here.</p>}
        {info?.supported && (
          <>
            <p>
              Only the numbers on this list can page this speaker. <strong>{BLOCKED_WORDS}</strong>
            </p>
            {info.unavailable && <p className="ph-banner ph-banner-warning" role="status">{info.unavailable.detail}</p>}
            {!info.unavailable && !info.can_edit && <p className="ph-banner ph-banner-warning" role="status">Your role can look at this list but not change it.</p>}
            {rows.length === 0 && <p className="ph-banner ph-banner-warning" role="status">{NOBODY_WORDS}</p>}
            {info.state === '' && <p className="ph-banner ph-banner-warning" role="status">{CANNOT_READ_WORDS}</p>}
            {rows.length > 0 && (
              <div className="ph-table-wrap">
                <table className="ph-table">
                  <caption className="ph-hint">{rows.length} of {max}</caption>
                  <thead><tr><th>Number</th><th>Name</th><th><span className="ph-sr-only">Actions</span></th></tr></thead>
                  <tbody>
                    {rows.map((r, i) => (
                      <tr key={r.number}>
                        <td data-label="Number">
                          {r.number}
                          {!known.has(r.number) && <> <StatusBadge tone="info">{NOT_IN_SYSTEM}</StatusBadge></>}{draftOnly.has(r.number) && <> <StatusBadge tone="info">Not live yet</StatusBadge></>}
                          {rowText(r, i) && <small className="ph-error" role="alert">{rowText(r, i)}</small>}
                        </td>
                        <td data-label="Name">{r.name || '—'}</td>
                        <td data-label=""><button className="ph-btn ph-btn-sm ph-btn-ghost" aria-label={`Remove ${r.number}`} disabled={!may} onClick={() => remove(r.number)}>Remove</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {rows.length === 0 && <p className="ph-hint">0 of {max}</p>}
            <p className="ph-hint">{NOT_AUTOMATIC}</p>
            {people.length > 0 && (
              <p className="ph-hint">
                {free.length === 0 ? 'Everyone in the phone system is on the list.' : `${free.length} ${free.length === 1 ? 'person is' : 'people are'} not on the list yet.`}
              </p>
            )}
            {notice && <p className="ph-hint" role="status">{notice}</p>}
            {over && <p className="ph-error" role="alert">{`The list holds up to ${max} numbers. Take some off before you save.`}</p>}

            <h3 className="pv-h">Add someone</h3>
            <div className="ph-field">
              <label htmlFor="pv-paging-person">Person</label>
              <select id="pv-paging-person" className="ph-input" value={person} disabled={!may} onChange={(e) => setPerson(e.target.value)}>
                <option value="">Choose a person…</option>
                {free.map((p) => <option key={p.extension} value={p.extension}>{p.name} ({p.extension}){p.draft_only ? ' (not live yet)' : ''}</option>)}
              </select>
            </div>
            <div className="ph-actions">
              <button className="ph-btn ph-btn-sm ph-btn-secondary" disabled={!may || !person} onClick={addPerson}>Add person</button>
              <button className="ph-btn ph-btn-sm ph-btn-secondary" disabled={!may || free.length === 0} onClick={addEveryone}>Allow everyone in this phone system</button>
            </div>

            {suggest.length > 0 && (
              <div className="ph-field">
                <span className="ph-hint" id="pv-paging-suggest">Door stations and paging groups</span>
                <div className="ph-actions" role="group" aria-labelledby="pv-paging-suggest">
                  {suggest.map((s) => (
                    <button key={s.number} className="ph-btn ph-btn-sm ph-btn-ghost" disabled={!may} onClick={() => addSuggested(s)}>{s.name ? `${s.name} (${s.number})` : s.number}</button>
                  ))}
                </div>
              </div>
            )}

            <form onSubmit={addNumber} noValidate>
              <div className="ph-field">
                <label htmlFor="pv-paging-number">Or a number</label>
                <input id="pv-paging-number" className="ph-input" inputMode="tel" autoComplete="off" value={number} disabled={!may}
                  aria-invalid={problem ? true : undefined} aria-describedby={problem ? 'pv-paging-hint pv-paging-problem' : 'pv-paging-hint'}
                  onChange={(e) => { setNumber(e.target.value); setProblem('') }} />
                <small id="pv-paging-hint" className="ph-hint">{NUMBER_HINT}</small>
              </div>
              <div className="ph-field">
                <label htmlFor="pv-paging-name">Name (optional)</label>
                <input id="pv-paging-name" className="ph-input" maxLength={MAX_NAME} value={name} disabled={!may} onChange={(e) => setName(e.target.value)} />
              </div>
              {problem && <p id="pv-paging-problem" className="ph-error" role="alert">{problem}</p>}
              <div className="ph-actions">
                <button type="submit" className="ph-btn ph-btn-sm ph-btn-secondary" disabled={!may}>Add number</button>
              </div>
            </form>

            <ErrorText>{error}</ErrorText>
            {dirty && <p className="ph-hint">You have changes that are not saved yet.</p>}
            {justSaved && !dirty && <p className="ph-banner ph-banner-ok" role="status">{SAVED_WORDS}</p>}
            {!dirty && info.state === 'failed' && (
              <div className="ph-banner ph-banner-error" role="alert">
                <p>{info.detail || 'The list was saved but could not be sent to the speaker.'}</p>
                <button className="ph-btn ph-btn-sm" disabled={!may} onClick={() => void again()}>Try again</button>
              </div>
            )}
            <p className="ph-hint">
              {info.state === '' && 'Not sent to the speaker yet.'}
              {info.state === 'pushed' && <><StatusBadge tone="ok">Sent</StatusBadge> {info.pushed_at ? `Last sent ${ago(info.pushed_at)}.` : ''}</>}
              {info.state === 'failed' && <><StatusBadge tone="error">Not sent</StatusBadge> {info.pushed_at ? `Last sent ${ago(info.pushed_at)}.` : 'It has not been sent yet.'}</>}
            </p>
          </>
        )}
        <div className="ph-modal-footer">
          <button className="ph-btn ph-btn-ghost" onClick={close}>Done</button>
          {info?.supported && <button className="ph-btn" disabled={!may || over || (!dirty && info.state !== '')} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</button>}
        </div>
      </div>
    </Modal>
  )
}
