import { useEffect, useState } from 'react'
import { Outlet, useLocation, useMatch, useNavigate } from 'react-router-dom'
import { config } from '../config'
import { useAuth } from '../auth/AuthContext'
import { orgPath, useOrgPath, useTenant } from '../auth/TenantContext'
import { AppShell, type NavGroup, type NavItem } from '../shell/AppShell'
import { loadApps } from '../shell/AppSwitcher'
import { settingsTabs } from '../pages/Hubs'
import { useCalling } from '../calling/CallingProvider'
import { SIGN_OUT_AFTER_911 } from '../calling/copy'
import { CallBanner, useCallBanner } from './CallBanner'
import { OpenBadge, useOpenProblems } from './Problems'

/** "Manage organization": people, sites and products are managed in the PhotonID directory app, not here. */
export const DIRECTORY_URL = config.directoryAppUrl

/** Someone who works on more than one customer: an integrator (partner staff), or Photon staff acting as one. They get the Customers list first.
 *  Several organizations of one's own, in none of which one administers anything (only `user`), are not that: the organization switcher is
 *  all they need. */
export const isIntegrator = (tenants: { source: string; role?: string }[]): boolean =>
  tenants.some((t) => t.source === 'partner') || (tenants.length > 1 && tenants.some((t) => t.role !== 'user'))

export function Layout() {
  const { me, signOut, source } = useAuth()
  const { tenants, current, can } = useTenant()
  const at = useOrgPath()
  const nav = useNavigate()
  const siteMatch = useMatch('/org/:orgSlug/site/:siteSlug/*')
  const calling = useCalling()
  const callBanner = useCallBanner()
  const problems = useOpenProblems()        // the Dashboard item's badge: open problems at the person's sites (STEP5-PLAN §3.12)
  // The person's lines are read again on every page they open here, so Calls appears (or goes) once a link, a publish or a gateway change
  // made it so, without a reload. (Before the provider has attached, the hub reads them itself.)
  const { pathname } = useLocation()
  const hub = calling?.hub
  const tid = current?.id
  useEffect(() => { if (tid) hub?.refresh(tid) }, [hub, tid, pathname])
  // Someone with only their own phone here (no part of the phone system to look after): the softphone and My phone, nothing else. They keep
  // the suite's app switcher only if another product is open to them (roles are per product: a user here may run something else), which the
  // directory says once per organization; they never get "Manage organization".
  const plain = !!current && !can('vox.phone_system.view') && settingsTabs(can).length === 0
  const orgKey = current ? current.slug || current.id : ''
  const [elsewhere, setElsewhere] = useState('')
  useEffect(() => {
    if (!plain || !orgKey) return
    let live = true
    void (async () => {
      try {
        const d = await loadApps(config.directoryApiUrl, await source.getAccessToken(), orgKey)
        if (live && d.apps.some((a) => a.key !== 'vox' && a.state === 'open')) setElsewhere(orgKey)
      } catch { /* the directory is not answering: no switcher until it does */ }
    })()
    return () => { live = false }
  }, [plain, orgKey, source])
  // Signing out leaves the page for PhotonID, which would cut a 911 call (D15): it waits until the call ends. Ordinary calls are hung up
  // cleanly first, so the other party is not left on a silent line.
  const [signOutAsked, setSignOutAsked] = useState(false)
  const emergency = calling?.sessions.some((s) => s.calls.some((c) => c.emergency)) ?? false
  const signOutHeld = signOutAsked && emergency
  useEffect(() => { if (!emergency) setSignOutAsked(false) }, [emergency])
  const leave = () => {
    if (emergency) return setSignOutAsked(true)
    calling?.hub.endCalls()
    void signOut()
  }
  // Photon staff may belong to no organization at all: they still get the shell, with Platform.
  if (!current && !me?.is_staff) return <NoOrganization />

  // The integrator's tool first (ARCHITECTURE §3): the customer's phone system, page by page. Pages a person has no use for are left out (a user
  // sees only their own phone), which keeps the list short on a phone. The API refuses them anyway.
  const items: (NavItem & { cap?: string })[] = !current ? [] : [
    ...(isIntegrator(tenants) ? [{ to: '/customers', label: 'Customers', icon: 'clients' as const }] : []),
    // Icons as photon-ui DESIGN.md "Icons" says (id1, 2026-11-14): a desk phone for phones, a handset for one's own, a call for live calls.
    { to: at(''), label: 'Dashboard', icon: 'overview', cap: 'vox.phone_system.view', end: true, badge: problems ? <OpenBadge open={problems} /> : undefined },
    { to: at('/users'), label: 'Users', icon: 'people', cap: 'vox.phone_system.view' },
    { to: at('/phones'), label: 'Phones', icon: 'deskphone', cap: 'vox.phone_system.view' },
    { to: at('/numbers'), label: 'Numbers', icon: 'numbers', cap: 'vox.phone_system.view' },
    { to: at('/call-flows'), label: 'Call flows', icon: 'flows', cap: 'vox.phone_system.view' },
    { to: at('/sites'), label: 'Sites', icon: 'sites', cap: 'vox.phone_system.view' },
    { to: at('/phone-system'), label: 'Phone system', icon: 'history', cap: 'vox.phone_system.view' },
    { to: at('/my-phone'), label: 'My phone', icon: 'phone', cap: 'vox.self.manage' },
  ]
  const visible = items.filter((i) => !i.cap || can(i.cap))
  // An admin has both; the self-service page is for people who have nothing else.
  const trimmed = visible.some((i) => i.to === at('')) ? visible.filter((i) => i.to !== at('/my-phone')) : visible
  // It stays in the account menu for an admin whose own lines are here (a direct member: partner staff hold none, D7): their devices and
  // Sign out are there.
  const myPhone = !!current && current.source === 'direct' && can('vox.self.manage') && !trimmed.some((i) => i.to === at('/my-phone'))
  // Calls (the browser softphone, docs/A1-PLAN.md §13.2) wherever this organization offers the app at all (its phone system has a gateway):
  // every direct member sees it, and the page says what their own line still needs, rather than the tab coming and going with their line.
  // It is kept out of the trimming above: admins make calls too. It goes after the Dashboard, or first.
  if (current && current.source === 'direct' && can('vox.self.manage') && calling?.hasGateway(current.id)) {
    trimmed.splice(trimmed[0]?.to === at('') ? 1 : 0, 0, { to: at('/calls'), label: 'Calls', icon: 'calls' })
  }
  const groups: NavGroup[] = [{ items: trimmed.map(({ cap: _cap, ...i }) => i) }]
  const footer: NavItem[] = []
  if (current && settingsTabs(can).length > 0) footer.push({ to: at('/settings'), label: 'Settings', icon: 'settings' })
  if (me?.is_staff) footer.push({ to: '/platform', label: 'Platform', icon: 'platform' })
  const who = me?.name || me?.email || 'Account'
  const ends = current?.expires_at ? new Date(current.expires_at) : null

  return (
    <AppShell
      product="PhotonVox"
      home={trimmed[0]?.to ?? '/'}
      apps={current && (!plain || elsewhere === orgKey) ? {
        current: 'vox', homeUrl: 'https://account.photonind.com/',
        load: async () => loadApps(config.directoryApiUrl, await source.getAccessToken(), current.slug || current.id, siteMatch?.params.siteSlug ?? null),
        // the list is asked for once per organization and site, not again at every re-render (load is a new function each time)
        loadKey: `${current.slug || current.id}/${siteMatch?.params.siteSlug ?? ''}`,
      } : undefined}
      groups={groups}
      footer={footer}
      switcher={!current ? <span className="ph-hint">Photon staff</span> : tenants.length > 1 ? (
        <select aria-label="Customer" className="ph-input" value={current.id}
          onChange={(e) => { const t = tenants.find((x) => x.id === e.target.value); if (t) nav(orgPath(t) + '/') }}>
          {tenants.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
      ) : <span className="ph-hint">{current.name}</span>}
      banner={callBanner || signOutHeld || current?.status === 'suspended' || ends ? <>
        {callBanner && calling && <CallBanner calling={calling} />}
        {signOutHeld && <div className="ph-banner ph-banner-warning" role="alert">{SIGN_OUT_AFTER_911}</div>}
        {current?.status === 'suspended' ? (
          <div className="ph-banner ph-banner-warning" role="alert">
            This organization’s PhotonVox plan needs attention. Until that is settled, nothing can be changed here. Contact Photon. Your phones and 911 are not affected by this.
          </div>
        ) : ends && (
          <div className="ph-banner ph-banner-info" role="status">Your access to {current?.name} ends {ends.toLocaleString()}.</div>
        )}
      </> : undefined}
      account={{
        name: who,
        detail: me?.email && me.email !== who ? me.email : undefined,
        actions: [
          ...(myPhone ? [{ label: 'My phone', to: at('/my-phone') }] : []),
          ...(plain ? [] : [{ label: 'Manage organization', onClick: () => window.open(DIRECTORY_URL, '_blank', 'noopener') }]),
          { label: 'Sign out', onClick: leave },
        ],
      }}
    >
      <Outlet />
    </AppShell>
  )
}

/** Signed in, but with no access to any organization in PhotonVox. */
function NoOrganization() {
  const { me, signOut } = useAuth()
  return (
    <div className="ph-auth">
      <div className="ph-card">
        <h1>No access to PhotonVox yet</h1>
        <p>{me?.email ? <>You are signed in as <strong>{me.email}</strong>, which</> : <>This account</>} isn’t a member of any organization that has PhotonVox.
          Ask an administrator of your organization, or your Photon partner, to add you, or switch to another account.</p>
        <p className="ph-hint">People and products are managed in <a href={DIRECTORY_URL}>Manage organization</a>.</p>
        <button className="ph-btn ph-btn-secondary" onClick={() => void signOut()}>Sign out</button>
      </div>
    </div>
  )
}
