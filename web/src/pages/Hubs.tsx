import { Navigate, NavLink, Outlet } from 'react-router-dom'
import { NUMBER_TRANSFERS } from '../api/transfers'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { PageHeader } from '../components/ui'

/** A page title over a row of tabs, one route per tab. Settings and Platform are both this shape. */
function Hub({ title, tabs }: { title: string; tabs: { to: string; label: string; end?: boolean }[] }) {
  return (
    <>
      <PageHeader title={title} />
      <nav className="ph-tabs" aria-label={title}>
        {tabs.map((t) => <NavLink key={t.to} to={t.to} end={t.end}>{t.label}</NavLink>)}
      </nav>
      <Outlet />
    </>
  )
}

/** The Settings tabs this person may use; they follow what the role can do (a user has none). */
export function settingsTabs(can: (capability: string) => boolean): { to: string; label: string }[] {
  const tabs = []
  // Relative: Settings lives in the organization's address (/org/<slug>/settings/…).
  if (can('vox.members.view')) tabs.push({ to: 'team', label: 'Team' })
  if (can('vox.phone_system.build')) tabs.push({ to: 'templates', label: 'Templates' })
  if (can('vox.phone_system.view')) tabs.push({ to: 'alerts', label: 'Alerts' })
  if (can('vox.console.manage')) tabs.push({ to: 'console', label: 'PhotonConsole connection' })
  if (can('vox.entry.manage')) tabs.push({ to: 'entry', label: 'PhotonEntry connection' })
  if (can('vox.audit.view')) tabs.push({ to: 'audit', label: 'Audit log' })
  return tabs
}

export function SettingsHub() {
  const { can } = useTenant()
  return <Hub title="Settings" tabs={settingsTabs(can)} />
}

export function SettingsIndex() {
  const { can } = useTenant()
  const tabs = settingsTabs(can)
  return tabs.length ? <Navigate to={tabs[0].to} replace /> : <NotForYou as="h2" />
}

export function PlatformHub() {
  const { me } = useAuth()
  return <Hub title="Platform" tabs={[
    { to: '/platform', label: 'Organizations', end: true },
    { to: '/platform/instances', label: 'Instances' },
    { to: '/platform/911', label: '911' },
    { to: '/platform/upstreams', label: 'Upstreams' },
    { to: '/platform/gdms', label: 'GDMS' },
    { to: '/platform/numbers', label: 'Number stock' },
    ...(me?.features?.includes(NUMBER_TRANSFERS) ? [{ to: '/platform/transfers', label: 'Transfers' }] : []),
    { to: '/platform/records', label: 'Records' },
  ]} />
}

/** The API says no (404/403) for anything outside a person's role; this is what they see if they follow a link there anyway. `as`: under a tab, whose
 *  page has its h1 already. */
export function NotForYou({ as }: { as?: 'h2' }) {
  return (
    <>
      <PageHeader title="Not in your role" as={as} />
      <div className="ph-empty"><p>Your role doesn’t include this page.</p><p className="ph-hint">If you need it, ask an owner or admin of your organization.</p></div>
    </>
  )
}
