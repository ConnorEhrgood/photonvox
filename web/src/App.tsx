import { Navigate, Outlet, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import logo from './assets/photon-logo.png'
import { useAuth } from './auth/AuthContext'
import { DevTokenPage } from './auth/DevTokenPage'
import { OrgRoute, orgPath, rememberedTenant, TenantProvider, ToCurrentOrg, useTenant } from './auth/TenantContext'
import { isIntegrator, Layout } from './components/Layout'
import { CallingProvider, useCalling } from './calling/CallingProvider'
import type { CallingDeps } from './calling/deps'
import { SignInAfterCall } from './components/CallBanner'
import { SiteStatus } from './components/SiteStatus'
import { Loading } from './components/ui'
import { CallsPage } from './pages/Calls'
import { MyPhonePage } from './pages/MyPhone'
import { CustomersPage } from './pages/Customers'
import { DashboardPage } from './pages/Dashboard'
import { NotForYou, PlatformHub, SettingsHub, SettingsIndex } from './pages/Hubs'
import { CallFlowsPage } from './pages/CallFlows'
import { Emergency911Page } from './pages/Emergency911'
import { NumberStockPage } from './pages/NumberStock'
import { NewTransferPage, TransfersPage } from './pages/Transfers'
import { TransferPage } from './pages/Transfer'
import { NumbersPage } from './pages/Numbers'
import { MoveOverPage } from './pages/MoveOver'
import { AddPhonesPage, PhonesPage } from './pages/Phones'
import { ButtonsPage } from './pages/Buttons'
import { PhonePage } from './pages/Phone'
import { OverviewPage } from './pages/Overview'
import { PlatformOrganizationsPage } from './pages/Platform'
import { RecordsPage } from './pages/Records'
import { SitesPage } from './pages/Sites'
import {
  AuditPage, GdmsPage,
  TemplatesPage,
} from './pages/Soon'
import { UpstreamsPage } from './pages/Upstreams'
import { ConsolePage } from './pages/Console'
import { InstancesPage } from './pages/Instances'
import { AlertsPage } from './pages/Alerts'
import { TeamPage } from './pages/Team'
import { UsersPage } from './pages/Users'
import { AccessPending, CallbackRoute, NoAccess, RequireSignIn, SignedOutRoute, SignInProblem, SigningIn } from './ph-auth/pages'
import { EntryPage } from './pages/Entry'

/** Everything but the auth routes needs a session. Signed out: straight to PhotonID with the deep link kept (the suite's sign-in contract, ph-auth).
 *  A 401 just after signing in, and any 403, are pages here: never another redirect. The browser softphone sits above every organization's
 *  pages, so a call survives navigation and organization switches (docs/A1-PLAN.md §13.2), and above the sign-in's own states, so a call
 *  also survives the sign-in ending (a refused token renewal, a deactivated person): `calling` replaces the browser in tests. */
function Protected({ calling }: { calling?: CallingDeps }) {
  return (
    <CallingProvider deps={calling}>
      <SignedIn />
    </CallingProvider>
  )
}

function SignedIn() {
  const { status, error, source, signIn, signOut } = useAuth()
  const calling = useCalling()
  const out = () => void signOut()
  // A call in progress holds every page but the app itself: leaving for PhotonID would cut it (a 911 call above all, D15). Ringing alone
  // holds nothing (the desk phone rings on).
  const onCall = calling?.sessions.some((s) => s.calls.some((c) => c.state !== 'ringing_in')) ?? false
  if (status !== 'ready' && onCall && calling) return <SignInAfterCall calling={calling} logo={logo} />
  if (status === 'loading') return <SigningIn logo={logo} title="Loading" hint="Opening PhotonVox." />
  if (status === 'signedOut') {
    if (source.supportsPaste) return <Navigate to="/login" replace /> // development builds: the paste-a-token page
    return <RequireSignIn auth={source.auth!} signedIn={false} logo={logo}>{null}</RequireSignIn>
  }
  if (status === 'problem') return <SignInProblem logo={logo} onRetry={() => void signIn()} onSignOut={out} detail="PhotonID signed you in, but PhotonVox did not accept the sign-in." />
  if (status === 'pending') return <AccessPending logo={logo} product="PhotonVox" onSignOut={out} />
  if (status === 'noAccess') return <NoAccess logo={logo} product="PhotonVox" detail={error} onSignOut={out} />
  if (status === 'signOutFailed') return <div className="ph-auth"><div className="ph-card"><h1>Sign out</h1><p className="ph-error" role="alert">Sign-out did not complete. Try again.</p><button className="ph-btn" onClick={out}>Try again</button></div></div>
  if (status === 'error') return <div className="ph-auth"><div className="ph-card"><h1>Something went wrong</h1><p className="ph-error">{error}</p><button className="ph-btn" onClick={() => location.reload()}>Try again</button></div></div>
  return (
    <TenantProvider>
      <Outlet />
    </TenantProvider>
  )
}

/** PhotonID sends the browser here with ?code=…: load the person, then go where they were headed. */
function Callback() {
  const { source, refreshMe } = useAuth()
  const nav = useNavigate()
  if (!source.auth) return <Navigate to="/login" replace />
  return <CallbackRoute auth={source.auth} logo={logo} onSignedIn={async (to) => { await refreshMe(); nav(to, { replace: true }) }} />
}

/** PhotonID's post-logout address: straight on to its sign-in form. */
function SignedOut() {
  const { source } = useAuth()
  if (!source.auth) return <Navigate to="/login" replace />
  return <SignedOutRoute auth={source.auth} logo={logo} />
}

/** Where "/" goes (the dashboard's app tile links here): the organization this person last opened in PhotonVox, else the only one, else the list to
 *  choose from; Platform for Photon staff with no organization of their own. Never a blank page. */
export function Home() {
  const { me } = useAuth()
  const { tenants } = useTenant()
  if (tenants.length === 0 && me?.is_staff) return <Navigate to="/platform" replace />     // Photon staff with no organization of their own
  const last = tenants.find((t) => t.id === rememberedTenant())
  if (last) return <Navigate to={orgPath(last) + '/'} replace />
  if (tenants.length === 1) return <Navigate to={orgPath(tenants[0]) + '/'} replace />
  if (isIntegrator(tenants)) return <Navigate to="/customers" replace />
  if (tenants.length > 1) return <Navigate to={orgPath(tenants[0]) + '/'} replace />      // several organizations, nothing to administer in any: the first; the switcher moves
  return <NotForYou />            // no organization (the shell says so): unreachable through Layout, kept as a guard
}

/** An organization's home in PhotonVox, /org/<slug>/: its phone system's overview, or "My phone" for someone who only has their own. */
export function OrgHome() {
  const { current, can } = useTenant()
  const calling = useCalling()
  if (can('vox.phone_system.view')) return <DashboardPage />
  // Someone with only their own phone starts at Calls where the app is offered, else at My phone. Wait for the answer rather than guess.
  const lines = current ? calling?.lines[current.id] : undefined
  if (calling && current && (lines === undefined || lines.status === 'loading')) return <Loading what="your phone" />
  // (a first read that failed goes to Calls too: its page says so, with Try again)
  return <Navigate to={lines?.status === 'error' || (lines?.status === 'ok' && lines.gateway) ? 'calls' : 'my-phone'} replace />
}

/** A site's home, /org/<slug>/site/<site-slug>/: its phones (a small status card under its title), then the site set up for phones (its
 *  911 address, numbers and hours). */
function SiteHome() {
  const { siteSlug = '' } = useParams()
  return <SitesPage only={siteSlug} status={<SiteStatus slug={siteSlug} />} />
}

/** A page for people whose role includes `cap`; anyone else following a link there is told so (the API refuses them anyway). */
function Needs({ cap, as }: { cap: string; as?: 'h2' }) {
  const { can } = useTenant()
  return can(cap) ? <Outlet /> : <NotForYou as={as} />
}

function PlatformOnly() {
  const { me } = useAuth()
  return me?.is_staff ? <Outlet /> : <Navigate to="/" replace />
}

const LEGACY = ['overview', 'phone-system', 'users', 'phones', 'numbers', 'call-flows', 'sites', 'monitor', 'my-phone', 'calls', 'settings']

export function App({ calling }: { calling?: CallingDeps } = {}) {
  return (
    <Routes>
      {/* `/login` is the development paste-a-token page; in production an old address for home. There is no sign-in page. */}
      <Route path="/login" element={<DevTokenPage />} />
      <Route path="/auth/callback" element={<Callback />} />
      <Route path="/auth/signed-out" element={<SignedOut />} />
      <Route element={<Protected calling={calling} />}>
        {/* An organization's pages live at /org/<slug>/… (the suite's addresses: switching product keeps the organization and site). */}
        <Route path="org/:orgSlug" element={<OrgRoute />}>
          <Route element={<Layout />}>
            <Route index element={<OrgHome />} />
            <Route element={<Needs cap="vox.self.manage" />}>
              <Route path="my-phone" element={<MyPhonePage />} />
              <Route path="calls" element={<CallsPage />} />
            </Route>
            <Route element={<Needs cap="vox.phone_system.view" />}>
              <Route path="phone-system" element={<OverviewPage />} />
              <Route path="overview" element={<Navigate to="../phone-system" replace />} />
              <Route element={<Needs cap="vox.phone_system.build" />}><Route path="move-over" element={<MoveOverPage />} /></Route>
              <Route path="users" element={<UsersPage />} />
              <Route path="phones" element={<PhonesPage />} />
              <Route path="phones/add" element={<AddPhonesPage />} />
              <Route path="phones/buttons" element={<ButtonsPage />} />
              <Route path="phones/ext/:extension" element={<PhonePage />} />
              <Route path="numbers" element={<NumbersPage />} />
              <Route path="call-flows" element={<CallFlowsPage />} />
              <Route path="sites" element={<SitesPage />} />
              <Route path="site/:siteSlug" element={<SiteHome />} />
              <Route path="monitor" element={<Navigate to=".." replace />} />
            </Route>
            <Route path="settings" element={<SettingsHub />}>
              <Route index element={<SettingsIndex />} />
              {/* One guard per tab, the capabilities settingsTabs lists them under: a direct URL is told so, and the page never mounts. */}
              <Route element={<Needs cap="vox.members.view" as="h2" />}><Route path="team" element={<TeamPage />} /></Route>
              <Route element={<Needs cap="vox.phone_system.build" as="h2" />}><Route path="templates" element={<TemplatesPage />} /></Route>
              <Route element={<Needs cap="vox.phone_system.view" as="h2" />}><Route path="alerts" element={<AlertsPage />} /></Route>
              <Route element={<Needs cap="vox.console.manage" as="h2" />}><Route path="console" element={<ConsolePage />} /></Route>
              <Route element={<Needs cap="vox.entry.manage" as="h2" />}><Route path="entry" element={<EntryPage />} /></Route>
              <Route element={<Needs cap="vox.audit.view" as="h2" />}><Route path="audit" element={<AuditPage />} /></Route>
            </Route>
            <Route path="*" element={<NotForYou />} />
          </Route>
        </Route>
        <Route element={<Layout />}>
          <Route index element={<Home />} />
          <Route path="customers" element={<CustomersPage />} />
          {/* Old addresses (before /org/): the same page in the current organization. */}
          {LEGACY.map((p) => <Route key={p} path={`${p}/*`} element={<ToCurrentOrg />} />)}
          <Route element={<PlatformOnly />}>
            <Route path="platform" element={<PlatformHub />}>
              <Route index element={<PlatformOrganizationsPage />} />
              <Route path="instances" element={<InstancesPage />} />
              <Route path="911" element={<Emergency911Page />} />
              <Route path="upstreams" element={<UpstreamsPage />} />
              <Route path="gdms" element={<GdmsPage />} />
              <Route path="numbers" element={<NumberStockPage />} />
              <Route path="transfers" element={<TransfersPage />} />
              <Route path="records" element={<RecordsPage />} />
            </Route>
            {/* One transfer is a page of its own, without the hub's tabs: it is worked on for weeks, also on a phone. */}
            <Route path="platform/transfers/new" element={<NewTransferPage />} />
            <Route path="platform/transfers/:id" element={<TransferPage />} />
          </Route>
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
