import { useMemo, useState } from 'react'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { ApiError } from '../api/client'
import type { CustomerNumber, EmergencyState, ImportRow, PhoneSystemSummary, Site, Template } from '../api/types'
import { PeopleButton, PeopleTable, usePeople } from '../components/PeopleTable'
import { StillThere } from '../components/OnTheWay'
import { ErrorText, Loading, Modal } from '../components/ui'
import { plural } from '../lib/format'
import { useKept } from '../lib/kept'
import type { Around } from '../lib/people'
import { useLoad } from '../lib/useLoad'
import { useOnTheWay } from '../lib/useOnTheWay'

const STEPS = ['Site and 911 address', 'Main number and template', 'People']
const EMPTY = { street: '', unit: '', city: '', state: '', zip: '' }
const START = { step: 0, site: '', address: EMPTY, location: '', number: '', template: 'ring-everyone' }
/** A template rings all its people as one ring group, which holds 200 (api/app/document/model.py). */
const MOST = 200

/** The errors of a request the API refused because of its rows (`strict`), or null for any other failure. */
export const refusedRows = (e: unknown): ImportRow[] | null => (e instanceof ApiError && e.data?.code === 'rows_need_attention' ? (e.data.rows as ImportRow[]) : null)

/** The new-customer wizard (ARCHITECTURE §3): a site and its emergency address, the main number and a template, then the people, in a table that checks
 *  each row as it is typed or pasted. It replaces the draft; nothing reaches the phones until someone presses Publish. What was entered is kept while the tab
 *  is open, so closing the wizard or reloading the page loses nothing. `ps` is the phone system as the page behind it shows it: one that somebody else has
 *  changed since is not replaced. `read` reads it again. */
export function SetupWizard({ ps, read, onClose, onDone }: { ps: PhoneSystemSummary; read: () => Promise<PhoneSystemSummary | null>; onClose: () => void; onDone: () => Promise<void> }) {
  const { api, me } = useAuth()
  const { current } = useTenant()
  const base = `/tenants/${current!.id}`
  const sites = useLoad(() => api.get<Site[]>(`${base}/sites`), [api, base])
  const templates = useLoad(() => api.get<Template[]>(`${base}/phone-system/templates`), [api, base])
  const assigned = useLoad(() => api.get<CustomerNumber[]>(`${base}/numbers`), [api, base])
  const { away } = useOnTheWay()                 // the main number is also what 911 and calls out show: one that is still with the old provider can't be it yet
  const place = `pv.setup.${me!.id}.${current!.id}`
  const [entered, setEntered, startOver] = useKept(place, START)
  const [earlier, setEarlier] = useState(entered.step > 0)          // it opened on what was entered before
  const { step, site, address, location, number, template } = entered
  const put = (over: Partial<typeof START>) => setEntered((s) => ({ ...s, ...over }))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const chosen = (sites.data?.some((s) => s.id === site) ? site : sites.data?.[0]?.id) ?? ''
  // The template starts the phone system afresh: nobody is in it yet, and this site is its only one.
  const around = useMemo<Around>(() => ({ site: chosen, sites: sites.data ?? [], numbers: null,
    draft: { version: 1, sites: { [chosen]: { emergency_location: location, emergency_number: number, caller_id: number } } } }), [chosen, sites.data, location, number])
  const people = usePeople(`${place}.people`, around, MOST)

  const saveAddress = () => run(async () => {
    // A site that already has an emergency address keeps it: the wizard uses it rather than adding a second.
    const known = (await api.get<EmergencyState>(`${base}/emergency`)).locations.find((l) => l.site_id === chosen)
    if (known) { put({ location: known.key, step: 1 }); return }
    await api.post(`${base}/sites/${chosen}/emergency-locations`, { key: 'main', ...address })
    put({ location: 'main', step: 1 })
  })
  const finish = () => run(async () => {
    const { text, ids } = people.text()
    try {
      await api.post(`${base}/phone-system/draft/template`, { template, site_id: chosen, location, main_number: number, users: text, strict: true, based_on: ps.draft_updated_at })
    } catch (e) {
      const rows = refusedRows(e)
      if (rows) { people.refuse(rows, ids); return }
      // An answer can be lost after the save: then the phone system is new, with these people and nobody else.
      const now = await read()
      if (!now || now.draft_updated_at === ps.draft_updated_at || !people.allIn(now.draft) || Object.keys(now.draft.users ?? {}).length !== people.count) throw e
    }
    startOver(); people.forget()
    await onDone()
  })
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement>) => put({ address: { ...address, [k]: e.target.value } })

  return (
    <Modal title="Set up the phone system" onClose={onClose} wide>
      {earlier && <p className="ph-hint">This is what you entered earlier. <button type="button" className="ph-link-button" onClick={() => { startOver(); people.act.clear(); setEarlier(false) }}>Start over</button></p>}
      <ol className="pv-steps">{STEPS.map((s, i) => <li key={s} aria-current={i === step ? 'step' : undefined}>{i + 1}. {s}</li>)}</ol>
      {step === 0 && (sites.data ? (
        <>
          <div className="ph-field">
            <label htmlFor="pv-site">Site</label>
            <select id="pv-site" className="ph-input" value={chosen} onChange={(e) => put({ site: e.target.value })}>
              {sites.data.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </div>
          <p className="ph-hint">Where help should go when someone calls 911 from this site: the street address, not a mailing address. Photon checks it against the 911 database before the site can have phones;
            you can carry on meanwhile. (If the site already has one, it is used.)</p>
          <div className="pv-row">
            <div className="ph-field"><label htmlFor="pv-street">Street</label><input id="pv-street" className="ph-input" value={address.street} onChange={set('street')} /></div>
            <div className="ph-field"><label htmlFor="pv-unit">Suite or floor</label><input id="pv-unit" className="ph-input" value={address.unit} onChange={set('unit')} /></div>
          </div>
          <div className="pv-row">
            <div className="ph-field"><label htmlFor="pv-city">City</label><input id="pv-city" className="ph-input" value={address.city} onChange={set('city')} /></div>
            <div className="ph-field"><label htmlFor="pv-state">State</label><input id="pv-state" className="ph-input" maxLength={2} value={address.state}
              onChange={(e) => put({ address: { ...address, state: e.target.value.toUpperCase() } })} /></div>
            <div className="ph-field"><label htmlFor="pv-zip">ZIP code</label><input id="pv-zip" className="ph-input" value={address.zip} onChange={set('zip')} /></div>
          </div>
          <ErrorText>{error}</ErrorText>
          <div className="ph-modal-footer"><button className="ph-btn" disabled={busy || !chosen} onClick={() => void saveAddress()}>Next</button></div>
        </>
      ) : <><ErrorText>{sites.error}</ErrorText><Loading what="sites" /></>)}
      {step === 1 && (
        <>
          <div className="ph-field">
            <label htmlFor="pv-number">Main number</label>
            <select id="pv-number" className="ph-input" value={number} onChange={(e) => put({ number: e.target.value })}>
              <option value="">Choose…</option>
              {(assigned.data ?? []).map((n) => <option key={n.number} value={n.number} disabled={away.has(n.number)}>{n.number}{away.has(n.number) ? ' (still with the old provider)' : ''}</option>)}
            </select>
            <StillThere numbers={(assigned.data ?? []).map((n) => n.number)} away={away} />
            {!!assigned.data?.length && assigned.data.every((n) => away.has(n.number)) && <small className="ph-error">The phone system needs a number that is here already to start with: ask Photon for one.</small>}
          </div>
          {!away.has(number) && assigned.data?.find((n) => n.number === number)?.e911 && <p className="ph-hint">{assigned.data.find((n) => n.number === number)!.e911!.text}</p>}
          {assigned.data?.length === 0 && <p className="ph-error">Photon has not assigned this customer any numbers yet: ask Photon for one (from stock or ported).</p>}
          <p className="ph-hint">One of this customer’s numbers. It is also the number a 911 call from the site shows, so the dispatcher can call back.</p>
          <fieldset className="ph-field">
            <legend>Template</legend>
            {(templates.data ?? []).map((t) => (
              <label key={t.key} className="ph-check">
                <input type="radio" name="pv-template" value={t.key} checked={template === t.key} onChange={() => put({ template: t.key })} />
                <span><strong>{t.name}</strong> <span className="ph-hint">{t.description}</span></span>
              </label>
            ))}
          </fieldset>
          <div className="ph-modal-footer">
            <button className="ph-btn ph-btn-secondary" onClick={() => put({ step: 0 })}>Back</button>
            <button className="ph-btn" disabled={!number.trim() || away.has(number)} onClick={() => put({ step: 2 })}>Next</button>
          </div>
        </>
      )}
      {step === 2 && (sites.data ? (
        <>
          <PeopleTable people={people} busy={busy} error={error} />
          <div className="ph-modal-footer">
            <button className="ph-btn ph-btn-secondary" onClick={() => put({ step: 1 })}>Back</button>
            <PeopleButton people={people} busy={busy} onSend={() => void finish()}
              words={(n) => (busy ? 'Creating…' : n ? `Create the phone system with ${plural(n, 'person', 'people')}` : 'Create the phone system')} />
          </div>
        </>
      ) : <><ErrorText>{sites.error}</ErrorText><Loading what="sites" /></>)}
    </Modal>
  )
}
