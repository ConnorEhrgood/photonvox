import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { useOrgPath } from '../auth/TenantContext'
import type { CallLayer, CallRules, CallRulesView, Draft, PhoneSystemSummary } from '../api/types'
import { formOf, formProblem, rulesOf, sameForm, type Scope } from '../lib/callrules'
import { plural } from '../lib/format'
import { useCallPreview } from '../lib/useCallPreview'
import { useLoad, type Loaded } from '../lib/useLoad'
import { CallRulesFields } from './CallRulesFields'
import type { UserChange } from './userChange'

/** The draft's call settings as the API resolves them (GET …/phone-system/call-rules), read again whenever the draft changes. */
export function useCallRules(base: string, ps: Loaded<PhoneSystemSummary | null>): Loaded<CallRulesView | null> {
  const { api } = useAuth()
  return useLoad(() => (ps.data ? api.get<CallRulesView>(`${base}/phone-system/call-rules`) : Promise.resolve(null)), [api, base, ps.data?.id, ps.data?.draft_updated_at])
}

type Save = (fn: (d: Draft) => Draft) => Promise<{ summary: PhoneSystemSummary } | { error: string }>

/** The people a default reaches, in words: who has their own setting, which safety lines keep what they have, and who follows it. */
function People({ layer, view, scope, siteNames }: { layer: CallLayer; view: CallRulesView; scope: Scope; siteNames: Record<string, string> }) {
  const path = useOrgPath()
  const name = (k: string) => view.users[k]?.name ?? k
  return (
    <div className="pv-cr-people">
      {layer.own.length > 0
        ? <p>{plural(layer.own.length, 'person', 'people')} {layer.own.length === 1 ? 'uses' : 'use'} their own setting: {layer.own.map(name).join(', ')}. <Link to={path('/users')}>Users</Link> changes it.</p>
        : <p className="ph-hint">Nobody has a setting of their own yet. Edit a person on <Link to={path('/users')}>Users</Link> to give one.</p>}
      {layer.keep.length > 0 && <p className="ph-hint">{layer.keep.map(name).join(', ')} {layer.keep.length === 1 ? 'is a safety line and keeps' : 'are safety lines and keep'} what the phone system has: this never applies to {layer.keep.length === 1 ? 'it' : 'them'}.</p>}
      {scope === 'organization' && layer.sites.length > 0 && <p>{plural(layer.sites.length, 'site')} {layer.sites.length === 1 ? 'has' : 'have'} a setting of their own: {layer.sites.map((s) => siteNames[s] ?? 'a site').join(', ')}.</p>}
      <p className="ph-hint">{layer.follow.length === 0 ? 'Nobody follows it yet.' : `${plural(layer.follow.length, 'person', 'people')} follow${layer.follow.length === 1 ? 's' : ''} it.`} Door stations never use it.</p>
    </div>
  )
}

/** The default for unanswered calls of the whole organization or of one site: the same fields as a person's, the live sentence, who it reaches, and the one button that saves it
 *  and puts it on the phones through the same change flow as a user's (components/userChange.tsx). `canEdit`: shown as words only for a person who may not change it. */
export function LayerRules({ id, scope, site, label, draft, view, base, canEdit, uc, save, siteNames }: {
  id: string; scope: 'organization' | 'site'; site?: string
  /** What the change is called in the change's words ("the unanswered-call setting", "the unanswered-call setting for Main office"). */
  label: string
  draft: Draft; view: CallRulesView; base: string; canEdit: boolean; uc: UserChange; save: Save; siteNames: Record<string, string>
}) {
  const saved: CallRules | null = scope === 'organization' ? view.organization : (view.sites[site!] ?? null)
  const layer = scope === 'organization' ? view.organization_view : view.site_views[site!]
  const [form, setForm] = useState(() => formOf(saved))
  const [tried, setTried] = useState(false)
  const problem = formProblem(form)
  const dirty = !sameForm(form, formOf(saved))
  const rules = problem ? null : rulesOf(form, saved)
  // Until something is changed, the page's own read is the answer; after, the API is asked what the new setting would do.
  const asked = useCallPreview(base, scope, site, rules, undefined, !dirty || !!problem)
  const first = { problems: [], notes: [], layer }
  const answer = dirty ? asked.preview : first
  const fresh = dirty ? asked.fresh : true
  const blocked = !!problem || (dirty && asked.fresh && (asked.preview?.problems.length ?? 0) > 0)
  const go = async () => {
    if (blocked || !dirty) { setTried(true); return }
    await uc.start({
      verb: 'edit', key: '', name: label, extension: '', rules: { part: scope === 'organization' ? 'call_rules' : 'site_call_rules' },
      save: () => save((d) => (scope === 'organization' ? { ...d, call_rules: rules } : { ...d, sites: { ...d.sites, [site!]: { ...d.sites![site!], call_rules: rules } } })),
    })
  }
  return (
    <div>
      {!canEdit && <p className="ph-hint">{scope === 'organization' ? 'Only an owner or an admin of the whole organization changes this.' : 'You can’t change the settings of this site.'}</p>}
      <fieldset disabled={!canEdit || uc.working} className="pv-layer-fields">
        <CallRulesFields id={id} scope={scope} draft={draft} form={form} onChange={setForm} preview={answer} fresh={fresh} failed={asked.failed} tried={tried}
          lead={scope === 'organization' ? 'For everyone with no setting of their own:' : 'For people here with no setting of their own:'} />
      </fieldset>
      <People layer={answer?.layer ?? layer} view={view} scope={scope} siteNames={siteNames} />
      {canEdit && (
        <div className="pv-layer-actions">
          <button type="button" className="ph-btn" aria-disabled={!dirty || blocked || uc.working} onClick={() => void go()}>Save and put on the phones</button>
          {!dirty && <small className="ph-hint">Nothing is changed.</small>}
          {tried && blocked && <small className="ph-error" role="alert">Fix the call settings first.</small>}
        </div>
      )}
    </div>
  )
}
