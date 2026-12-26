import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath, useTenant } from '../auth/TenantContext'
import type { ButtonPhone, ButtonProblem, ButtonsOverview, Layout, LayoutDetail, LayoutScope, Named, SavedLayout } from '../api/buttons'
import { ButtonsEditor } from '../components/ButtonsEditor'
import { PersonPicker } from '../components/ButtonFields'
import { PutOnPhones } from '../components/PutOnPhones'
import { ErrorText, Loading, Modal, PageHeader } from '../components/ui'
import { type Layer, namesOf, sameLayout, tidy } from '../lib/buttons'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { NotForYou } from './Hubs'

const FOLLOW_MS = 4000
const keyOf = (scope: LayoutScope, ref: string) => `${scope}|${ref}`
/** What somebody is working on, and the version they started from: another one saved since is never written over. Kept in this tab, so that a look at another page loses nothing. */
type Drafts = Record<string, { base: number; layout: Layout }>
const kept = (key: string): Drafts => { try { return JSON.parse(sessionStorage.getItem(key) ?? '{}') as Drafts } catch { return {} } }
const keep = (key: string, d: Drafts) => { try { if (Object.keys(d).length) sessionStorage.setItem(key, JSON.stringify(d)); else sessionStorage.removeItem(key) } catch { /* not kept: only a reload loses it */ } }
const clean = (m: string) => m.replace(/^(GRP26\d\d)[PWG]$/, '$1')
const tidied = (l: Layout): Layout => Object.fromEntries(Object.entries(l).map(([p, b]) => [p, tidy(b)]))
const SCOPES: { scope: LayoutScope; name: string }[] = [{ scope: 'org', name: 'Everybody' }, { scope: 'site', name: 'One site' }, { scope: 'model', name: 'One phone model' }, { scope: 'person', name: 'One person' }]
const WHOLE_ORG = 'Only somebody who looks after the whole organization can change these buttons.'

/** Phone buttons (docs/PHONE-BUTTONS.md): what the buttons on desk phones do, for everybody, a site, a phone model or one person, on a picture of the phone; then putting them on the phones. */
export function ButtonsPage({ followMs = FOLLOW_MS }: { followMs?: number }) {
  const { current, can } = useTenant()
  return can('vox.phone_system.view') && current?.features?.includes('phone_buttons') ? <Buttons followMs={followMs} /> : <NotForYou />
}

function Buttons({ followMs }: { followMs: number }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const at = useOrgPath()
  const [params, setParams] = useSearchParams()
  const base = `/tenants/${current!.id}/buttons`
  const load = useLoad(() => api.get<ButtonsOverview>(base), [api, base])
  const phones = useLoad(() => api.get<ButtonPhone[]>(`${base}/phones`), [api, base])
  usePolling(phones.reload, followMs, (phones.data ?? []).some((p) => ['waiting', 'sent'].includes(p.state) && !(p.state === 'sent' && p.why)))
  const o = load.data

  const asked = params.get('for') as LayoutScope | null
  const scope: LayoutScope = SCOPES.some((s) => s.scope === asked) ? asked! : 'org'
  const used = o?.shapes.filter((s) => s.used) ?? []
  const fallback: Record<LayoutScope, string> = { org: '', site: o?.sites[0]?.id ?? '', model: (used[0] ?? o?.shapes[0])?.model ?? '', person: o?.people[0]?.key ?? '' }
  const ref = scope === 'org' ? '' : params.get('ref') || fallback[scope]
  const choose = (s: LayoutScope, r = '') => { setError(null); setNews(null); setParams(s === 'org' ? {} : { for: s, ...(r ? { ref: r } : {}) }, { replace: true }) }

  // What is saved, by layout: the shared ones came with the page, a person's own is asked for when somebody looks at them.
  const [fetched, setFetched] = useState<Record<string, SavedLayout>>({})
  const [elsewhere, setElsewhere] = useState<Record<string, Named>>({})
  const store = `pv.buttons.${current!.id}`
  const [drafts, setDrafts] = useState<Drafts>(() => kept(store))
  useEffect(() => keep(store, drafts), [store, drafts])
  const now = useRef(drafts)
  now.current = drafts
  const [refused, setRefused] = useState<Record<string, ButtonProblem[]>>({})
  const [error, setError] = useState<string | null>(null)
  const [stale, setStale] = useState<string | null>(null)
  const [news, setNews] = useState<string | null>(null)
  // The Save button goes away with what was saved, and on a phone the sentence about it is further down: the keyboard and the page go there.
  const said = useRef<HTMLParagraphElement>(null)
  useEffect(() => { if (news && document.activeElement === document.body) said.current?.focus() }, [news])
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState<'copy' | 'versions' | null>(null)
  const [model, setModel] = useState('')
  const saved = useMemo(() => ({ ...Object.fromEntries((o?.layouts ?? []).map((l) => [keyOf(l.scope, l.ref), l as SavedLayout])), ...fetched }), [o, fetched])
  const id = keyOf(scope, ref)
  const person = scope === 'person' ? o?.people.find((p) => p.key === ref) : undefined
  const read = useCallback(async (s: LayoutScope, r: string) => {
    const d = await api.get<LayoutDetail>(`${base}/layouts/${s}?ref=${encodeURIComponent(r)}`)
    setElsewhere((e) => ({ ...e, ...d.elsewhere }))
    setFetched((f) => ({ ...f, [keyOf(s, r)]: { number: d.number, buttons: d.buttons, at: d.at, by: d.by } }))
    return d
  }, [api, base])
  const missing = scope === 'person' && !!person && fetched[id] === undefined
  useEffect(() => { if (missing) void read('person', ref).catch((e: Error) => setError(e.message)) }, [missing, read, ref])

  const unsaved = Object.keys(drafts)
  useEffect(() => {
    if (!unsaved.length) return
    const ask = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [unsaved.length])

  const theirPhone = phones.data?.find((p) => p.user?.key === ref && scope === 'person')
  const shapes = o?.shapes ?? []
  const shape = shapes.find((s) => s.model === (scope === 'model' ? ref : model || clean(theirPhone?.model ?? ''))) ?? used[0] ?? shapes[0]
  const nameOf = useCallback((s: LayoutScope, r: string): string =>
    s === 'org' ? 'everybody' : s === 'site' ? o?.sites.find((x) => x.id === r)?.name ?? 'the site' : s === 'model' ? `every ${r}` : o?.people.find((x) => x.key === r)?.name ?? 'this person', [o])
  const layoutOf = useCallback((k: string): Layout => drafts[k]?.layout ?? saved[k]?.buttons ?? {}, [drafts, saved])
  const above = useMemo<Layer[]>(() => {
    const refs: [LayoutScope, string][] = scope === 'org' ? [] : [['org', ''], ...(scope === 'person' && person ? [['site', person.site_id] as [LayoutScope, string]] : []), ...(scope === 'person' && shape ? [['model', shape.model] as [LayoutScope, string]] : [])]
    return refs.map(([s, r]) => ({ scope: s, ref: r, name: nameOf(s, r), layout: layoutOf(keyOf(s, r)) }))
  }, [scope, person, shape, nameOf, layoutOf])
  const layer = useMemo<Layer>(() => ({ scope, ref, name: nameOf(scope, ref), layout: layoutOf(id) }), [scope, ref, id, nameOf, layoutOf])
  const relevant = useMemo(() => (phones.data ?? []).filter((p) => scope === 'org' || (scope === 'site' && p.site_id === ref) || (scope === 'model' && clean(p.model) === ref) || (scope === 'person' && p.user?.key === ref)), [phones.data, scope, ref])
  const siteNames = useMemo(() => Object.fromEntries((o?.sites ?? []).map((s) => [s.id, s.name])), [o])
  const names = useMemo(() => namesOf(o?.people ?? [], o?.groups ?? [], { ...(o?.elsewhere ?? {}), ...elsewhere }), [o, elsewhere])

  if (!o) return <><PageHeader title="Phone buttons" />{load.error ? <ErrorText>{load.error}</ErrorText> : <Loading what="the buttons" />}</>
  const siteCan = Object.fromEntries(o.sites.map((s) => [s.id, s.can_edit]))
  const editable = scope === 'org' || scope === 'model' ? o.can_edit_all : scope === 'site' ? !!siteCan[ref] : !!person && !!siteCan[person.site_id]
  const change = (l: Layout) => {
    setNews(null)
    setRefused((r) => ({ ...r, [id]: [] }))
    setDrafts((d) => { const { [id]: _old, ...rest } = d; return sameLayout(l, saved[id]?.buttons ?? {}) ? rest : { ...rest, [id]: { base: _old?.base ?? saved[id]?.number ?? 0, layout: l } } })
  }
  const undo = () => { setDrafts({}); setRefused({}); setError(null); setStale(null) }
  const save = async () => {
    setBusy(true); setError(null); setStale(null); setNews(null)
    try {
      let left = false
      for (const k of Object.keys(drafts)) {
        const [s, r] = k.split('|') as [LayoutScope, string]
        try {
          const got = await api.put<SavedLayout>(`${base}/layouts/${s}?ref=${encodeURIComponent(r)}`, { base: drafts[k].base, buttons: tidied(drafts[k].layout) })
          setFetched((f) => ({ ...f, [k]: got }))
          // What somebody changed while a slow server was saving isn't in what it saved: it stays, on top of that version.
          const more = now.current[k] && now.current[k].layout !== drafts[k].layout
          left ||= more
          setDrafts((d) => { const { [k]: mine, ...rest } = d; return more ? { ...rest, [k]: { base: got.number, layout: mine.layout } } : rest })
        } catch (e) {
          choose(s, r)
          if (e instanceof ApiError && Array.isArray(e.data?.problems)) setRefused((x) => ({ ...x, [k]: e.data!.problems as ButtonProblem[] }))
          if (e instanceof ApiError && e.data?.code === 'changed') setStale(k)
          throw e
        }
      }
      if (!left) setNews('Saved. No phone has changed yet: put the buttons on the phones below.')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      await Promise.all([load.reload(), phones.reload()])
    }
  }
  const theirs = async (k: string) => {
    const [s, r] = k.split('|') as [LayoutScope, string]
    try { await read(s, r) } catch (e) { setError(e instanceof Error ? e.message : String(e)); return }       // mine stays until theirs is here
    setDrafts((d) => { const { [k]: _mine, ...rest } = d; return rest })
    setStale(null); setError(null)
  }
  const count = Object.keys(saved[id]?.buttons ?? {}).length

  return (
    <>
      <PageHeader title="Phone buttons"><Link className="ph-btn ph-btn-ghost" to={at('/phones')}>All phones</Link></PageHeader>
      <p className="ph-hint pb-intro">Choose what the buttons on the desk phones do. Saving changes no phone; you put the buttons on the phones when you are ready.</p>

      <div className="pb-whose">
        <div className="ph-tabs" role="tablist" aria-label="Whose buttons">
          {SCOPES.map((s) => <button key={s.scope} type="button" role="tab" aria-selected={scope === s.scope} className={scope === s.scope ? 'active' : ''} onClick={() => choose(s.scope)}>{s.name}</button>)}
        </div>
        <div className="pb-which">
          {scope === 'site' && <label className="ph-field">Site<select className="ph-input" value={ref} onChange={(e) => choose('site', e.target.value)}>{o.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>}
          {scope === 'person' && (o.people.length ? <PersonPicker label="Person" people={o.people.map((p) => ({ ...p, refused: '' }))} value={ref} onChange={(k) => k && choose('person', k)} /> : <p>There is nobody on the phone system yet.</p>)}
          <label className="ph-field">{scope === 'model' ? 'Phone model' : 'Shown on a'}
            <select className="ph-input" value={shape?.model ?? ''} onChange={(e) => (scope === 'model' ? choose('model', e.target.value) : setModel(e.target.value))}>
              {used.length > 0 && <optgroup label="Phones you have">{used.map((s) => <option key={s.model}>{s.model}</option>)}</optgroup>}
              <optgroup label={used.length ? 'Others' : 'Models'}>{shapes.filter((s) => !s.used).map((s) => <option key={s.model}>{s.model}</option>)}</optgroup>
            </select>
          </label>
        </div>
        <p className="ph-hint pb-order">{ORDER_WORDS[scope](nameOf(scope, ref), o.sites.find((s) => s.id === person?.site_id)?.name, shape?.model)}</p>
      </div>

      {!editable && <div className="ph-banner ph-banner-info">{scope === 'org' || scope === 'model' ? WHOLE_ORG : 'You can look at these buttons, but not change them.'}</div>}
      {missing ? <Loading what="their buttons" /> : shape && (scope !== 'person' || person) && (
        <ButtonsEditor key={id} shape={shape} above={above} layer={layer} saved={saved[id]?.buttons ?? {}} people={o.people} groups={o.groups} names={names} can={o.can} refused={refused[id] ?? []} editable={editable} onChange={change} />
      )}

      <div className={`pb-save${unsaved.length ? ' pb-save-on' : ''}`} role="region" aria-label="Save">
        <ErrorText>{error}</ErrorText>
        <div role="status" aria-live="polite">{news && <p className="ph-banner ph-banner-ok" ref={said} tabIndex={-1}>{news}</p>}</div>
        {stale && <button type="button" className="ph-btn ph-btn-secondary" onClick={() => void theirs(stale)}>Load theirs, drop mine</button>}
        {unsaved.length > 0 && (
          <div className="pb-savebar">
            <span>Not saved: {unsaved.map((k) => nameOf(...(k.split('|') as [LayoutScope, string]))).join(', ')}</span>
            <button type="button" className="ph-btn ph-btn-ghost" disabled={busy} onClick={undo}>Undo</button>
            <button type="button" className="ph-btn" disabled={busy} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</button>
          </div>
        )}
        {unsaved.length === 0 && (
          <div className="ph-actions">
            {scope === 'person' && editable && count > 0 && o.people.length > 1 && <button type="button" className="ph-btn ph-btn-sm ph-btn-secondary" onClick={() => setDialog('copy')}>Copy to other people…</button>}
            {scope !== 'org' && editable && count > 0 && <button type="button" className="ph-btn ph-btn-sm ph-btn-ghost" onClick={() => change({})}>{scope === 'person' ? 'Make all of them the same as everybody’s' : 'Clear this layout'}</button>}
            {(saved[id]?.number ?? 0) > 0 && <button type="button" className="ph-btn ph-btn-sm ph-btn-ghost" onClick={() => setDialog('versions')}>Earlier versions…</button>}
          </div>
        )}
      </div>

      <ErrorText>{phones.error}</ErrorText>
      {phones.data ? <PutOnPhones phones={relevant} base={`${base}/phones`} siteNames={siteNames} unsaved={unsaved.length > 0} onDone={phones.reload} /> : <Loading what="the phones" />}
      {scope === 'org' && o.can_edit_all && <Choices o={o} base={base} onDone={load.reload} />}

      {dialog === 'copy' && person && <CopyDialog o={o} from={person.key} base={base} siteCan={siteCan} onClose={() => setDialog(null)} onDone={async (said) => { setDialog(null); setFetched({ [id]: saved[id] }); setNews(said); await Promise.all([load.reload(), phones.reload()]) }} />}
      {dialog === 'versions' && <VersionsDialog scope={scope} refOf={ref} name={nameOf(scope, ref)} base={base} number={saved[id]?.number ?? 0} editable={editable} onClose={() => setDialog(null)}
        onDone={async (got) => { setDialog(null); setFetched((f) => ({ ...f, [id]: got })); setNews('That version is saved again. No phone has changed yet.'); await phones.reload() }} />}
    </>
  )
}

const ORDER_WORDS: Record<LayoutScope, (name: string, site?: string, model?: string) => string> = {
  org: () => 'Every phone starts with these. A site, a phone model or a person can have something else on a button.',
  site: (name) => `Buttons in italics aren’t ${name}’s own: they are what everybody has.`,
  model: (name) => `These win over everybody’s and a site’s, on ${name}. Buttons in italics are what everybody has.`,
  person: (name, site, model) => `Buttons in italics aren’t ${name}’s own: they are what everybody${site ? `, ${site}` : ''}${model ? ` or every ${model}` : ''} has.`,
}

function Choices({ o, base, onDone }: { o: ButtonsOverview; base: string; onDone: () => Promise<void> }) {
  const { api } = useAuth()
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const secret = o.people.filter((p) => p.private)
  const put = async (body: Record<string, unknown>) => {
    setBusy(true); setError(null)
    try { await api.put(`${base}/choices`, body); await onDone() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setBusy(false) }
  }
  const setSecret = (keys: string[]) => put({ private_people: keys })
  return (
    <section className="pb-choices" aria-labelledby="pb-choices">
      <h2 id="pb-choices" className="pv-h">Who may do what</h2>
      <ErrorText>{error}</ErrorText>
      <label className="ph-check"><input type="checkbox" checked={o.own_buttons} disabled={busy} onChange={(e) => void put({ own_buttons: e.target.checked })} /> People may change the buttons on their own phone</label>
      <p className="ph-hint">They do it under My phone. You see their changes here, and can undo them.</p>
      <h3 className="pb-sub">Nobody can see when these people are on a call</h3>
      {secret.length === 0 ? <p className="ph-hint">Nobody is on this list: anybody can have anybody’s status on a button, within your organization only.</p>
        : <ul className="pv-plain pb-chips">{secret.map((p) => <li key={p.key}>{p.name} <button type="button" className="ph-link-button" disabled={busy} onClick={() => void setSecret(secret.filter((x) => x.key !== p.key).map((x) => x.key))} aria-label={`Take ${p.name} off the list`}>Remove</button></li>)}</ul>}
      <PersonPicker label="Add somebody" people={o.people.filter((p) => !p.private).map((p) => ({ ...p, refused: '' }))} value={undefined} onChange={(k) => k && void setSecret([...secret.map((p) => p.key), k])} />
    </section>
  )
}

function CopyDialog({ o, from, base, siteCan, onClose, onDone }: { o: ButtonsOverview; from: string; base: string; siteCan: Record<string, boolean>; onClose: () => void; onDone: (said: string) => Promise<void> }) {
  const { api } = useAuth()
  const [to, setTo] = useState<string[]>([])
  const [filter, setFilter] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const source = o.people.find((p) => p.key === from)!
  const others = o.people.filter((p) => p.key !== from && siteCan[p.site_id])
  const shown = others.filter((p) => `${p.name} ${p.extension}`.toLowerCase().includes(filter.trim().toLowerCase()))
  const go = async () => {
    setBusy(true); setError(null)
    try {
      const r = await api.post<{ copied: number }>(`${base}/copy`, { person: from, to })
      await onDone(`${source.name}’s buttons are ${r.copied === 1 ? 'one other person’s' : `${r.copied} other people’s`} too. No phone has changed yet.`)
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); setBusy(false) }
  }
  return (
    <Modal title={`Copy ${source.name}’s buttons`} onClose={onClose}>
      <p className="ph-hint">The buttons {source.name} has of their own. What everybody has, everybody has already.</p>
      <label className="ph-field">Find somebody<input className="ph-input" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Name or extension" /></label>
      <ul className="pv-plain pb-copy-list">
        {shown.map((p) => (
          <li key={p.key}><label className="ph-check"><input type="checkbox" checked={to.includes(p.key)} onChange={(e) => setTo(e.target.checked ? [...to, p.key] : to.filter((k) => k !== p.key))} />
            <span>{p.name} <span className="ph-hint">{p.extension}{p.own ? ` · their own ${p.own === 1 ? 'button is' : `${p.own} buttons are`} replaced` : ''}</span></span></label></li>
        ))}
        {shown.length === 0 && <li className="ph-hint">Nobody here is called that.</li>}
      </ul>
      <ErrorText>{error}</ErrorText>
      <div className="ph-modal-footer">
        <button type="button" className="ph-btn ph-btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="ph-btn" disabled={busy || to.length === 0} onClick={() => void go()}>{to.length === 0 ? 'Copy' : `Copy to ${to.length} ${to.length === 1 ? 'person' : 'people'}`}</button>
      </div>
    </Modal>
  )
}

function VersionsDialog({ scope, refOf, name, base, number, editable, onClose, onDone }: { scope: LayoutScope; refOf: string; name: string; base: string; number: number; editable: boolean; onClose: () => void; onDone: (got: SavedLayout) => Promise<void> }) {
  const { api } = useAuth()
  const path = `${base}/layouts/${scope}`
  const q = `?ref=${encodeURIComponent(refOf)}`
  const d = useLoad(() => api.get<LayoutDetail>(path + q), [api, path, q])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const again = async (n: number) => {
    setBusy(true); setError(null)
    try { await onDone(await api.post<SavedLayout>(`${path}/restore${q}`, { base: number, number: n })) } catch (e) { setError(e instanceof Error ? e.message : String(e)); setBusy(false) }
  }
  return (
    <Modal title={`Earlier versions: ${name}`} onClose={onClose}>
      <ErrorText>{d.error ?? error}</ErrorText>
      {d.loading && !d.data && <Loading what="the versions" />}
      <ol className="pv-plain pb-versions">
        {(d.data?.versions ?? []).map((v) => (
          <li key={v.number}>
            <div><strong>Version {v.number}</strong> <span className="ph-hint">{v.at && new Date(v.at).toLocaleString()} · {v.by} · {Object.keys(v.buttons).length} button{Object.keys(v.buttons).length === 1 ? '' : 's'}</span>{v.note && <div className="ph-hint">{v.note}</div>}</div>
            {v.number === d.data!.number ? <span className="ph-hint">Now</span> : editable && <button type="button" className="ph-btn ph-btn-sm ph-btn-secondary" disabled={busy} onClick={() => void again(v.number)} aria-label={`Use version ${v.number} again`}>Use again</button>}
          </li>
        ))}
      </ol>
    </Modal>
  )
}
