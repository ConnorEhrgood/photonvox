import { useCallback, useMemo, useState } from 'react'
import { ApiError } from '../api/client'
import type { ButtonProblem, Layout, MyButtonsView, MyLineButtons, SavedLayout } from '../api/buttons'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { type Layer, namesOf, sameLayout, tidy } from '../lib/buttons'
import { useLoad } from '../lib/useLoad'
import { usePolling } from '../lib/usePolling'
import { ButtonsEditor } from './ButtonsEditor'
import { PutOnPhones } from './PutOnPhones'
import { ErrorText } from './ui'

const NO_SITES = {}
/** The buttons of one's own desk phone, under My phone, where the admin allows it; nothing at all otherwise. */
export function MyButtons({ followMs = 4000 }: { followMs?: number }) {
  const { current } = useTenant()
  return current?.features?.includes('phone_buttons') ? <Mine followMs={followMs} /> : null
}

function Mine({ followMs }: { followMs: number }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const path = `/tenants/${current!.id}/me/buttons`
  const load = useLoad(() => api.get<MyButtonsView>(path), [api, path])
  usePolling(load.reload, followMs, (load.data?.lines ?? []).some((l) => l.phones.some((p) => ['waiting', 'sent'].includes(p.state) && !(p.state === 'sent' && p.why))))
  if (!load.data) return <ErrorText>{load.error}</ErrorText>
  if (!load.data.allowed) return null
  return <><ErrorText>{load.error}</ErrorText>{load.data.lines.filter((l) => l.phones.length > 0).map((l) => <Line key={l.person} line={l} view={load.data!} path={path} reload={load.reload} />)}</>
}

function Line({ line, view, path, reload }: { line: MyLineButtons; view: MyButtonsView; path: string; reload: () => Promise<void> }) {
  const { api } = useAuth()
  // What isn't saved, and the version it started from: the page follows the phone meanwhile, and what an admin saved since is never written over.
  const [draft, setDraft] = useState<{ base: number; layout: Layout } | null>(null)
  const [stale, setStale] = useState(false)
  const [refused, setRefused] = useState<ButtonProblem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const people = view.people ?? []
  const groups = view.groups ?? []
  const model = line.phones[0].model.replace(/^(GRP26\d\d)[PWG]$/, '$1')
  const shape = view.shapes?.find((s) => s.model === model)
  const names = useMemo(() => namesOf(people, groups, line.elsewhere), [people, groups, line.elsewhere])
  const above = useMemo<Layer[]>(() => (['org', 'site', 'model'] as const).flatMap((scope) => line.above.filter((l) => l.scope === scope && (scope !== 'model' || l.ref === model))
    .map((l) => ({ scope, ref: l.ref, name: 'everybody', layout: l.buttons }))), [line.above, model])
  const layer = useMemo<Layer>(() => ({ scope: 'person', ref: line.person, name: 'you', layout: draft?.layout ?? line.buttons }), [draft, line])
  const change = useCallback((l: Layout) => { setRefused([]); setDraft((d) => (sameLayout(l, line.buttons) ? null : { base: d?.base ?? line.number, layout: l })) }, [line.buttons, line.number])
  const drop = () => { setDraft(null); setRefused([]); setError(null); setStale(false) }
  if (!shape) return null
  const save = async () => {
    setBusy(true); setError(null)
    try {
      const got = await api.put<SavedLayout>(`${path}/${line.person}`, { base: draft!.base, buttons: Object.fromEntries(Object.entries(draft!.layout).map(([p, b]) => [p, tidy(b)])) })
      await reload()
      setDraft((d) => (d && d.layout !== draft!.layout ? { base: got.number, layout: d.layout } : null))         // what was changed while it saved stays
    } catch (e) {
      if (e instanceof ApiError && Array.isArray(e.data?.problems)) setRefused(e.data.problems as ButtonProblem[])
      if (e instanceof ApiError && e.data?.code === 'changed') setStale(true)
      setError(e instanceof Error ? e.message : String(e))
    } finally { setBusy(false) }
  }
  return (
    <section className="pb-mine" aria-label="The buttons on your desk phone">
      <h2 className="pv-h">The buttons on your desk phone</h2>
      <ButtonsEditor shape={shape} above={above.length ? above : [{ scope: 'org', ref: '', name: 'everybody', layout: {} }]} layer={layer} saved={line.buttons} people={people} groups={groups} names={names} can={view.can!} refused={refused} editable onChange={change} />
      <ErrorText>{error}</ErrorText>
      {stale && <button type="button" className="ph-btn ph-btn-secondary" onClick={() => void reload().then(drop)}>Load theirs, drop mine</button>}
      {draft && (
        <div className="pb-savebar">
          <span>Not saved yet</span>
          <button type="button" className="ph-btn ph-btn-ghost" disabled={busy} onClick={drop}>Undo</button>
          <button type="button" className="ph-btn" disabled={busy} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</button>
        </div>
      )}
      <PutOnPhones phones={line.phones} base={`${path}/${line.person}/phones`} siteNames={NO_SITES} unsaved={!!draft} onDone={reload} own />
    </section>
  )
}
