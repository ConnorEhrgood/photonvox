import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { EmergencyState, PhoneSystemSummary, Version } from '../api/types'
import { meWith, OWNER, renderApp, USER } from '../test/helpers'
import { Emergency911Page } from './Emergency911'
import { OverviewPage } from './Overview'
import { APP_ONLY_UNANSWERED, APP_ONLY_VOICEMAIL, appOnlyNote, UsersPage } from './Users'

const B = '/tenants/t1'
const SITES = [{ id: 's1', slug: 'cw-main', name: 'Main office', address: '', timezone: 'America/New_York' }, { id: 's2', slug: 'cw-annex', name: 'Annex', address: '', timezone: 'America/New_York' }]
const NONE = new Response(JSON.stringify({ detail: { code: 'no_phone_system', detail: 'This organization has no phone system yet.' } }), { status: 404 })
const PS = (over: Partial<PhoneSystemSummary> = {}): PhoneSystemSummary => ({
  id: 'ps1', status: 'new', domain: 'k3x9q2.sip.photoninfra.xyz', instance: 'colo-a', published_version: null, adopted: false, apps: false, draft_updated_at: '2026-11-13T12:00:00Z',
  draft: { version: 1, users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', email: 'ada@example.com' },
    'u-pat': { name: 'Pat Pastor', site: 's2', extension: '102', direct_number: '+17245550123', show: 'direct' } },
  numbers: { '+17245550100': { site: 's1', open: { group: 'everyone' } } }, groups: { everyone: { members: ['u-ada'] } } },
  problems: [], drift: { checked_at: null, changed: 0, missing: 0, extra: [] }, ...over,
})
const V = (n: number, state: Version['state'], over: Partial<Version> = {}): Version => ({
  number: n, state, note: '', error: '', created_by: 'Tech', created_at: '2026-11-13T12:00:00Z', published_at: null,
  checks: { passed: 4, total: 4, failed: [] }, ...over,
})
/** What the API answers when a row is not right (`strict`): every row, each with its errors. */
const NO_ROWS = (...rows: object[]) => new Response(JSON.stringify({ detail: { code: 'rows_need_attention', detail: 'Some rows need attention. Nothing was saved.', rows } }), { status: 422 })
const E911: EmergencyState = { locations: [], numbers: [{ number: '+17245550100', status: 'unconfirmed', location_id: 'l1', confirmed_at: null },
  { number: '+17245550111', status: 'confirmed', location_id: 'l1', confirmed_at: '2026-11-13T12:00:00Z' }], requests: [] }

describe('the overview', () => {
  it('offers to set up a phone system, and the wizard builds it from a template and the people typed into its table', async () => {
    let created = false
    let filled = false
    let refuse = true
    const { calls } = renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: () => (filled ? PS() : created ? PS({ draft: { version: 1 } }) : NONE.clone()),
      [`POST ${B}/phone-system`]: () => { created = true; return PS({ draft: { version: 1 } }) },
      [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/emergency`]: { locations: [], numbers: [], requests: [] },
      [`GET ${B}/sites`]: SITES, [`GET ${B}/numbers`]: [{ number: '+17245550100', carrier: 'htc' }],
      [`GET ${B}/phone-system/templates`]: [{ key: 'ring-everyone', name: 'Small office', description: 'Rings everyone.' }, { key: 'front-desk-menu', name: 'Front desk menu', description: 'A menu.' }],
      [`POST ${B}/sites/s1/emergency-locations`]: { id: 'l1', key: 'main', status: 'pending' },
      [`POST ${B}/phone-system/draft/template`]: () => {
        if (refuse) return NO_ROWS({ problems: [] }, { problems: ['extension 101 is taken'], errors: [{ field: 'extension', message: 'extension 101 is taken' }] })
        filled = true
        return PS()
      },
    } })
    await userEvent.click(await screen.findByRole('button', { name: 'Set up the phone system' }))
    const dialog = await screen.findByRole('dialog', { name: 'Set up the phone system' })
    await userEvent.type(within(dialog).getByLabelText('Street'), '100 Main St')
    await userEvent.type(within(dialog).getByLabelText('City'), 'Pittsburgh')
    await userEvent.type(within(dialog).getByLabelText('State'), 'pa')
    await userEvent.type(within(dialog).getByLabelText('ZIP code'), '15222')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Next' }))
    await userEvent.selectOptions(await within(dialog).findByLabelText('Main number'), '+17245550100')
    await userEvent.click(within(dialog).getByRole('radio', { name: /Front desk menu/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Next' }))
    expect(within(dialog).queryByLabelText('Direct number, row 1')).toBeNull()                       // only the main number is there, and everybody shows it already
    await userEvent.type(within(dialog).getByLabelText('Name, row 1'), 'Ada{enter}Bo')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create the phone system with 2 people' }))
    expect(await within(dialog).findByText('Extension 101 is taken.')).toBeInTheDocument()          // the API is the judge
    expect(within(dialog).getByLabelText('Extension, row 2')).toHaveFocus()
    refuse = false
    await userEvent.keyboard('105')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create the phone system with 2 people' }))
    expect(await screen.findByRole('button', { name: 'Publish' })).toBeEnabled()
    const address = calls.find((c) => c.path.endsWith('/emergency-locations'))!.body
    expect(address).toMatchObject({ key: 'main', street: '100 Main St', state: 'PA', zip: '15222' })
    expect(calls.find((c) => c.path.endsWith('/draft/template'))!.body).toMatchObject({ template: 'front-desk-menu', site_id: 's1', location: 'main', main_number: '+17245550100' })
    expect(calls.filter((c) => c.path.endsWith('/draft/template')).map((c) => c.body)[1]).toMatchObject({ strict: true, users: 'name,extension,email,direct_number,site\nAda,100,,,\nBo,105,,,' })
    expect(sessionStorage.length).toBe(0)                                                            // done: nothing is kept
  })

  it('the wizard keeps what was entered when it is closed or gone back in, and starts over when asked', async () => {
    const routes = { [`GET ${B}/phone-system`]: PS({ draft: { version: 1 } }), [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/sites`]: SITES, [`GET ${B}/numbers`]: [{ number: '+17245550100', carrier: 'htc' }],
      [`GET ${B}/phone-system/templates`]: [], [`GET ${B}/emergency`]: { locations: [{ id: 'l1', site_id: 's2', key: 'annex', address: {}, status: 'validated', note: '' }], numbers: [], requests: [] },
      [`POST ${B}/phone-system/draft/template`]: new Response(JSON.stringify({ detail: 'The engine is away.' }), { status: 503 }) }
    const { unmount } = renderApp(<OverviewPage />, { routes })
    const open = async () => { await userEvent.click(await screen.findByRole('button', { name: 'Set up from a template' })); return within(await screen.findByRole('dialog')) }
    let d = await open()
    await userEvent.selectOptions(await d.findByLabelText('Site'), 's2')
    await userEvent.click(d.getByRole('button', { name: 'Next' }))
    await userEvent.selectOptions(await d.findByLabelText('Main number'), '+17245550100')
    await userEvent.click(d.getByRole('button', { name: 'Next' }))
    expect(d.getByLabelText('Name, row 1')).toHaveFocus()
    expect(d.getByLabelText('Site, row 1')).toHaveValue('s2')
    await userEvent.type(d.getByLabelText('Name, row 1'), 'Ada')
    await userEvent.click(d.getByRole('button', { name: 'Back' }))
    expect(d.getByLabelText('Main number')).toHaveValue('+17245550100')
    await userEvent.click(d.getByRole('button', { name: 'Next' }))
    expect(d.getByLabelText('Name, row 1')).toHaveValue('Ada')
    unmount()                                                                                       // a reload
    renderApp(<OverviewPage />, { routes })
    d = await open()
    expect(await d.findByLabelText('Name, row 1')).toHaveValue('Ada')
    await userEvent.click(d.getByRole('button', { name: 'Create the phone system with 1 person' }))
    expect(await d.findByRole('alert')).toHaveTextContent('The engine is away.')
    await userEvent.click(d.getByRole('button', { name: 'Start over' }))
    expect(d.getByLabelText('Site')).toHaveValue('s1')
    expect(d.queryByText(/what you entered earlier/)).toBeNull()
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith('pv.setup'))).toEqual([])
  })

  it('the wizard never replaces what somebody saved meanwhile unseen, and knows its own save when only the answer was lost', async () => {
    const at = (n: number) => `2026-11-13T12:00:0${n}Z`
    let now = PS({ draft: { version: 1 }, draft_updated_at: at(0) })
    let answer: 'changed' | 'lost' = 'changed'
    const changed = new Response(JSON.stringify({ detail: { code: 'draft_changed', detail: 'The phone system was changed by someone else since this page loaded. Nothing was saved.' } }), { status: 409 })
    const { calls } = renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: () => now, [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/sites`]: SITES, [`GET ${B}/numbers`]: [{ number: '+17245550100', carrier: 'htc' }], [`GET ${B}/phone-system/templates`]: [],
      [`GET ${B}/emergency`]: { locations: [{ id: 'l1', site_id: 's1', key: 'main', address: {}, status: 'validated', note: '' }], numbers: [], requests: [] },
      [`POST ${B}/phone-system/draft/template`]: () => {
        if (answer === 'changed') { now = PS({ draft_updated_at: at(1) }); return changed.clone() }
        now = PS({ draft_updated_at: at(2), draft: { version: 1, users: { 'u-olga': { name: 'Olga', site: 's1', extension: '100' } } } })
        return new Response('', { status: 502 })
      },
    } })
    await userEvent.click(await screen.findByRole('button', { name: 'Set up from a template' }))
    const d = within(await screen.findByRole('dialog'))
    await userEvent.click(await d.findByRole('button', { name: 'Next' }))
    await userEvent.selectOptions(await d.findByLabelText('Main number'), '+17245550100')
    await userEvent.click(d.getByRole('button', { name: 'Next' }))
    await userEvent.type(d.getByLabelText('Name, row 1'), 'Olga')
    const create = d.getByRole('button', { name: 'Create the phone system with 1 person' })
    await userEvent.click(create)
    expect(await d.findByRole('alert')).toHaveTextContent('changed by someone else')
    expect(d.getByLabelText('Name, row 1')).toHaveValue('Olga')
    answer = 'lost'
    await userEvent.click(create)                                                                    // now they know: it goes in place of what is there
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls.filter((c) => c.path.endsWith('/draft/template')).map((c) => (c.body as { based_on: string }).based_on)).toEqual([at(0), at(1)])
    expect(sessionStorage.length).toBe(0)
  })

  it('a template is not offered to someone limited to some sites: it is the whole organization’s', async () => {
    const one = meWith({ ...OWNER, role: 'admin', scope: { sites: ['s1'] } })
    const routes = { [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/emergency`]: { locations: [], numbers: [], requests: [] } }
    const { unmount } = renderApp(<OverviewPage />, { me: one, routes: { ...routes, [`GET ${B}/phone-system`]: PS() } })
    expect(await screen.findByRole('button', { name: 'Publish' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /template/ })).toBeNull()
    unmount()
    renderApp(<OverviewPage />, { me: one, routes: { ...routes, [`GET ${B}/phone-system`]: NONE.clone() } })
    expect(await screen.findByText('Your partner or an administrator sets it up.')).toBeInTheDocument()
  })

  it('a site that already has an address keeps it, and the wizard can go back', async () => {
    const { calls } = renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ draft: { version: 1 } }), [`GET ${B}/phone-system/versions`]: [],
      [`GET ${B}/emergency`]: { locations: [{ id: 'l1', site_id: 's2', key: 'annex', address: {}, status: 'validated', note: '' }], numbers: [], requests: [] },
      [`GET ${B}/sites`]: SITES, [`GET ${B}/phone-system/templates`]: [], [`GET ${B}/numbers`]: [],
    } })
    await userEvent.click(await screen.findByRole('button', { name: 'Set up from a template' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.selectOptions(within(dialog).getByLabelText('Site'), 's2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Next' }))
    expect(await within(dialog).findByText(/has not assigned this customer any numbers yet/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Back' }))
    expect(within(dialog).getByLabelText('Street')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('offers a template to start again only on a phone system PhotonVox built, never on one taken over in place', async () => {
    const routes = (adopted: boolean) => ({
      [`GET ${B}/phone-system`]: PS({ adopted, published_version: 1, draft: { version: 1, users: { 'u-ada': { name: 'Ada Front', extension: '100', site: 's1' } } } as PhoneSystemSummary['draft'] }),
      [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/emergency`]: { locations: [], numbers: [], requests: [] }, [`GET ${B}/sites`]: SITES, [`GET ${B}/phone-system/templates`]: [] })
    const { unmount } = renderApp(<OverviewPage />, { routes: routes(false) })
    expect(await screen.findByRole('button', { name: 'Start again from a template' })).toBeInTheDocument()
    unmount()
    renderApp(<OverviewPage />, { routes: routes(true) })
    expect(await screen.findByRole('button', { name: 'Publish' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /template/ })).toBeNull()
  })

  it('shows problems that stop publishing, and the wizard reports errors', async () => {
    renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ problems: [{ path: 'sites.s1.emergency_location', code: 'emergency_location_unvalidated', message: 'The emergency address is not validated yet.' }] }),
      [`GET ${B}/phone-system/versions`]: [], [`GET ${B}/emergency`]: { locations: [], numbers: [], requests: [] },
      [`GET ${B}/sites`]: SITES, [`GET ${B}/phone-system/templates`]: [],
      [`POST ${B}/sites/s1/emergency-locations`]: new Response(JSON.stringify({ detail: { detail: 'The address is not complete.' } }), { status: 422 }),
    } })
    expect(await screen.findByText('The emergency address is not validated yet.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Start again from a template' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Next' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The address is not complete.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('publishes, shows versions with their check, and goes back to an earlier one', async () => {
    let versions = [V(2, 'failed', { error: '1 of 4 checks failed; version 1 restored', note: '',
      checks: { passed: 2, total: 4, failed: [{ kind: 'route', number: '911', expected: ['emergency g1 911'], got: null },
        { kind: 'inbound', number: '+17245550100', expected: ['reached group-everyone'], got: 'reached 100' },
        { kind: 'route', number: '19005550100', expected: ['blocked premium'], got: 'national g1' }] } }), V(1, 'ready', { published_at: '2026-11-13T12:00:00Z' })]
    const { calls } = renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ status: 'failed', published_version: 1 }), [`GET ${B}/phone-system/versions`]: () => versions,
      [`GET ${B}/emergency`]: E911,
      [`POST ${B}/phone-system/publish`]: () => { versions = [V(3, 'queued'), ...versions]; return V(3, 'queued') },
      [`POST ${B}/phone-system/versions/1/restore`]: () => V(4, 'queued'),
    } })
    expect(await screen.findByText('Last publish failed')).toBeInTheDocument()
    expect(await screen.findByText('911: should go out the emergency route, dialing 911; went nowhere')).toBeInTheDocument()
    expect(screen.getByText('2 of 4 test calls passed')).toBeInTheDocument()
    expect(screen.getByText('+17245550100: should reach group-everyone; reached 100')).toBeInTheDocument()
    expect(screen.getByText('19005550100: should go blocked (premium); went out the national route, dialing —')).toBeInTheDocument()
    expect(screen.getByText('911 address unconfirmed')).toBeInTheDocument()
    expect(screen.getByText('911 address confirmed')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText('Waiting')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled()          // one at a time
    versions = [V(3, 'ready'), V(1, 'superseded')]
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.path)).toEqual([`${B}/phone-system/publish`])
  })

  it('offers to go back to a superseded version', async () => {
    const { calls } = renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ status: 'ready', published_version: 2 }), [`GET ${B}/emergency`]: E911,
      [`GET ${B}/phone-system/versions`]: [V(2, 'ready', { note: 'restored from version 1' }), V(1, 'superseded', { checks: { passed: 0, total: 0, failed: [] } })],
      [`POST ${B}/phone-system/versions/1/restore`]: V(3, 'queued'),
    } })
    expect(await screen.findByText('Running')).toBeInTheDocument()
    expect(screen.getByText('restored from version 1')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Go back to version 1' }))
    expect(calls.some((c) => c.path === `${B}/phone-system/versions/1/restore`)).toBe(true)
  })

  it('says when the engine holds something else after a failed publish', async () => {
    renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ status: 'failed', published_version: 1, drift: { checked_at: 'x', changed: 2, missing: 1, extra: [] } }),
      [`GET ${B}/phone-system/versions`]: [V(2, 'failed'), V(1, 'ready')], [`GET ${B}/emergency`]: E911,
    } })
    expect(await screen.findByRole('status')).toHaveTextContent('What is on the engine is not version 1 (2 changes, 1 removed). Publish again, or go back to version 1. If that fails, contact Photon.')
  })

  it('names the numbers whose 911 address nobody checks with the carrier, with the address PhotonVox has', async () => {
    const at = (id: string, unit: string) => ({ id, site_id: 's1', key: id, status: 'validated' as const, note: '', address: { street: '1 Church St', unit, city: 'Hickory', state: 'PA', zip: '15340' } })
    const page = (not_checked: object[]) => renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ status: 'ready', published_version: 1 }), [`GET ${B}/phone-system/versions`]: [V(1, 'ready')],
      [`GET ${B}/emergency`]: { locations: [at('l1', ''), at('l2', 'Floor 2')], numbers: [], requests: [], not_checked } } })
    const { unmount } = page([{ number: '+17245550100', site_id: 's1', location_id: 'l1' }, { number: '+17245550111', site_id: 's1', location_id: 'l2' },
      { number: '+17245550122', site_id: 's9', location_id: null }])
    const card = await screen.findByRole('region', { name: '911 addresses' })
    expect(within(card).getByRole('note')).toHaveTextContent('PhotonVox doesn’t check these numbers’ 911 addresses with the carrier.')
    expect(within(card).getAllByRole('listitem').map((x) => x.textContent)).toEqual(['+17245550100 Not checked 1 Church St, Hickory, PA 15340',
      '+17245550111 Not checked 1 Church St, Floor 2, Hickory, PA 15340', '+17245550122 Not checked No address in PhotonVox'])
    unmount()
    page([{ number: '+17245550100', site_id: 's1', location_id: 'l1' }])
    expect(await screen.findByRole('note')).toHaveTextContent('PhotonVox doesn’t check this number’s 911 address with the carrier.')
  })

  it('says when someone changed the engine by hand', async () => {
    renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ status: 'changed', published_version: 1, drift: { checked_at: 'x', changed: 1, missing: 2, extra: [{ table: 'v_extensions', uuid: 'u', label: '555' }] } }),
      [`GET ${B}/phone-system/versions`]: [V(1, 'ready')], [`GET ${B}/emergency`]: E911,
    } })
    expect(await screen.findByRole('status')).toHaveTextContent('(1 change, 2 removed)')
    expect(screen.getByText(/left alone: 555/)).toBeInTheDocument()
  })

  it('during Photon’s maintenance it says so, and offers neither Publish nor an earlier version', async () => {
    renderApp(<OverviewPage />, { routes: {
      [`GET ${B}/phone-system`]: PS({ published_version: 2, held: 'Photon is preparing maintenance on this phone system.' }),
      [`GET ${B}/phone-system/versions`]: [V(2, 'ready'), V(1, 'superseded')], [`GET ${B}/emergency`]: E911,
    } })
    expect(await screen.findByRole('status')).toHaveTextContent('Photon is preparing maintenance on this phone system.')
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled()
    expect(await screen.findByText('Version 1')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Go back to version/ })).toBeNull()
  })

  it('a person who cannot build sees it without the buttons, and errors are shown', async () => {
    renderApp(<OverviewPage />, { me: meWith({ ...OWNER, capabilities: ['vox.phone_system.view'] }), routes: { [`GET ${B}/phone-system`]: NONE.clone() } })
    expect(await screen.findByText('Your partner or an administrator sets it up.')).toBeInTheDocument()
    renderApp(<OverviewPage />, { routes: { [`GET ${B}/phone-system`]: new Response(JSON.stringify({ detail: 'boom' }), { status: 500 }) } })
    expect(await screen.findByRole('alert')).toHaveTextContent('boom')
  })

  it('a failed start says why', async () => {
    renderApp(<OverviewPage />, { routes: { [`GET ${B}/phone-system`]: NONE.clone(),
      [`POST ${B}/phone-system`]: new Response(JSON.stringify({ detail: { code: 'no_instance', detail: 'No engine is available yet.' } }), { status: 409 }) } })
    await userEvent.click(await screen.findByRole('button', { name: 'Set up the phone system' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No engine is available yet.')
  })
})

describe('users', () => {
  it('lists the draft’s people and imports more into a group', async () => {
    let added = false
    let refuse = true
    const { calls } = renderApp(<UsersPage />, { routes: {
      [`GET ${B}/phone-system`]: () => PS(added ? { draft: { ...PS().draft, users: { ...PS().draft.users, 'u-cy': { name: 'Cy', site: 's1', extension: '103' } } } } : {}),
      [`GET ${B}/sites`]: SITES,
      [`POST ${B}/phone-system/import`]: () => {
        if (refuse) { refuse = false; return NO_ROWS({ problems: ['no name'] }) }
        added = true
        return { rows: [{ line: 2, id: 'u-cy', user: { name: 'Cy', site: 's1', extension: '103' }, problems: [], errors: [] }], ready: 1 }
      },
    } })
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    expect(screen.getByText('+17245550123')).toBeInTheDocument()
    expect(screen.getByText('Annex')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Import users' }))
    const dialog = await screen.findByRole('dialog', { name: 'Import users' })
    fireEvent.paste(within(dialog).getByLabelText('Name, row 1'), { clipboardData: { getData: () => 'Name\tExt\nCy\t102' } })
    expect(within(dialog).getByText('Pat Pastor already has 102.')).toBeInTheDocument()
    await userEvent.clear(within(dialog).getByLabelText('Extension, row 1'))
    await userEvent.tab()
    expect(within(dialog).getByLabelText('Extension, row 1')).toHaveValue('101')
    await userEvent.selectOptions(within(dialog).getByLabelText('Default site'), 's2')
    expect(within(dialog).getByLabelText('Also add them to')).toHaveValue('everyone')
    await userEvent.selectOptions(within(dialog).getByLabelText('Direct number, row 1'), '+17245550100')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add 1 user' }))
    expect(await within(dialog).findByText('No name.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Name, row 1'), 'd')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add 1 user' }))
    expect(await screen.findByText('Cy')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)[1]).toEqual(
      { text: 'name,extension,email,direct_number,site\nCyd,101,,+17245550100,', site_id: 's2', group: 'everyone', apply: true, strict: true })
  })

  it('an import whose answer was lost is done when they are all in; one that somebody else was before says who has the extension', async () => {
    let users = PS().draft.users!
    let mine = true
    const { calls } = renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: () => PS({ draft: { ...PS().draft, users } }), [`GET ${B}/sites`]: SITES,
      [`POST ${B}/phone-system/import`]: () => {
        users = { ...users, ...(mine ? { 'u-cy': { name: 'Cy', site: 's1', extension: '101' } } : { 'u-ed': { name: 'Ed Else', site: 's1', extension: '103' } }) }
        return mine ? new Response('', { status: 502 }) : NO_ROWS({ problems: ['extension 103 is taken'], errors: [{ field: 'extension', message: 'extension 103 is taken' }] })
      } } })
    const add = async (name: string) => {
      await userEvent.click(await screen.findByRole('button', { name: 'Import users' }))
      const d = within(await screen.findByRole('dialog', { name: 'Import users' }))
      await userEvent.type(d.getByLabelText('Name, row 1'), name)
      await userEvent.click(d.getByRole('button', { name: 'Add 1 user' }))
      return d
    }
    await add('Cy')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(await screen.findByText('Cy')).toBeInTheDocument()
    mine = false
    const d = await add('Di')
    expect(await d.findByText('Ed Else already has 103.')).toBeInTheDocument()
    await userEvent.clear(d.getByLabelText('Extension, row 1'))
    await userEvent.tab()
    expect(d.getByLabelText('Extension, row 1')).toHaveValue('104')                                  // the next one that is free now
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(2)
  })

  it('an import starts at a site the phone system has, whatever the alphabet says', async () => {
    const main = { emergency_location: 'main', emergency_number: '+17245550100', caller_id: '+17245550100' }
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS({ draft: { ...PS().draft, sites: { s1: main } } }), [`GET ${B}/sites`]: [SITES[1], SITES[0]] } })
    await userEvent.click(await screen.findByRole('button', { name: 'Import users' }))
    expect(await screen.findByLabelText('Default site')).toHaveValue('s1')
    expect(screen.getByLabelText('Site, row 1')).toHaveValue('s1')
  })

  it('someone limited to some sites imports at theirs, and is not offered a ring group', async () => {
    const { calls } = renderApp(<UsersPage />, { me: meWith({ ...OWNER, role: 'admin', scope: { sites: ['s2'] } }), routes: { [`GET ${B}/phone-system`]: PS(), [`GET ${B}/sites`]: SITES,
      [`POST ${B}/phone-system/import`]: { rows: [], ready: 1 } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Import users' }))
    const d = within(await screen.findByRole('dialog'))
    expect(d.queryByLabelText('Also add them to')).toBeNull()
    expect(d.queryByLabelText('Default site')).toBeNull()
    await userEvent.type(d.getByLabelText('Name, row 1'), 'Cy')
    await userEvent.click(d.getByRole('button', { name: 'Add 1 user' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls.find((c) => c.method === 'POST')!.body).toMatchObject({ site_id: 's2', group: null })
  })

  it('without a phone system, or without people, says what to do; import errors are shown', async () => {
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: NONE.clone(), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText(/has no phone system yet/)).toBeInTheDocument()
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS({ draft: { version: 1 } }), [`GET ${B}/sites`]: SITES,
      [`POST ${B}/phone-system/import`]: new Response(JSON.stringify({ detail: 'bad paste' }), { status: 422 }) } })
    expect(await screen.findByText(/No users yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Import users' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByLabelText('Also add them to')).toBeNull()
    await userEvent.type(within(dialog).getByLabelText('Name, row 1'), 'x')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add 1 user' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('bad paste')
  })

  it('chooses where each person’s calls ring, and says what app only means', async () => {
    let draft = PS().draft
    const { calls } = renderApp(<UsersPage />, { routes: {
      [`GET ${B}/phone-system`]: () => PS({ draft, apps: true }), [`GET ${B}/sites`]: SITES,
      [`PUT ${B}/phone-system/draft`]: (body) => { draft = (body as { document: typeof draft }).document; return PS({ draft, apps: true }) },
    } })
    const ada = await screen.findByRole('combobox', { name: 'Where calls ring for Ada Front' })
    expect(ada).toHaveValue('everywhere')
    expect(within(ada).getAllByRole('option').map((o) => o.textContent)).toEqual(['Everywhere', 'PhotonVox app only', 'Desk phone only'])
    expect(screen.queryByText(APP_ONLY_VOICEMAIL)).toBeNull()
    await userEvent.selectOptions(ada, 'app')
    expect(await screen.findByText('Calls will go to voicemail until this person sets up the app.')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Where calls ring for Ada Front' })).toHaveValue('app')
    const sent = calls.filter((c) => c.method === 'PUT').map((c) => (c.body as { document: typeof draft }).document.users!)
    expect(sent[0]['u-ada']).toEqual({ name: 'Ada Front', site: 's1', extension: '100', email: 'ada@example.com', ring: 'app' })
    expect(sent[0]['u-pat']).toEqual(PS().draft.users!['u-pat'])                    // nobody else changes
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Where calls ring for Pat Pastor' }), 'desk')
    expect(await screen.findByRole('combobox', { name: 'Where calls ring for Pat Pastor' })).toHaveValue('desk')
    expect(screen.getAllByText(APP_ONLY_VOICEMAIL)).toHaveLength(1)                 // desk only needs no note
    expect(screen.queryByText(/can’t be changed on this phone system yet/)).toBeNull()
  })

  it('says where an app-only person’s calls go: voicemail, or unanswered where the site hangs up or their voicemail is off', async () => {
    expect(appOnlyNote({ name: 'A', site: 's1', extension: '100' })).toBe(APP_ONLY_VOICEMAIL)
    expect(appOnlyNote({ name: 'A', site: 's1', extension: '100' }, { emergency_location: 'l', emergency_number: '+1', caller_id: '+1', unreachable: 'voicemail' })).toBe(APP_ONLY_VOICEMAIL)
    expect(appOnlyNote({ name: 'A', site: 's1', extension: '100' }, { emergency_location: 'l', emergency_number: '+1', caller_id: '+1', unreachable: 'none' })).toBe(APP_ONLY_UNANSWERED)
    expect(appOnlyNote({ name: 'A', site: 's1', extension: '100', voicemail: false })).toBe(APP_ONLY_UNANSWERED)
    const d = PS().draft
    const draft = { ...d, sites: { s2: { emergency_location: 'annex', emergency_number: '+17245550110', caller_id: '+17245550110', unreachable: 'none' as const } },
      users: { 'u-ada': { ...d.users!['u-ada'], ring: 'app' as const, voicemail: false }, 'u-pat': { ...d.users!['u-pat'], ring: 'app' as const } } }
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS({ draft, apps: true }), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findAllByText('Calls will go unanswered until this person sets up the app.')).toHaveLength(2)
    expect(screen.queryByText(APP_ONLY_VOICEMAIL)).toBeNull()
  })

  it('a problem with a person’s choice is shown under it instead of the note', async () => {
    const d = PS().draft
    const draft = { ...d, users: { ...d.users, 'u-pat': { ...d.users!['u-pat'], ring: 'app' as const, caller_id: '+17245550123' } } }
    const problems = [{ path: 'users.u-pat.ring', code: 'ring_emergency_callback', message: 'A 911 call-back number rings this user, so their calls must also ring their desk phone: it may be the phone that called 911.' },
      { path: 'users.u-pat.ring.x', code: 'other', message: 'not this one' }, { path: 'sites.s1.caller_id', code: 'not_held', message: 'nor this' }]
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS({ draft, apps: true, problems }), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText(/A 911 call-back number rings this user/)).toBeInTheDocument()
    expect(screen.queryByText(APP_ONLY_VOICEMAIL)).toBeNull()
    expect(screen.queryByText('not this one')).toBeNull()
    expect(screen.queryByText('nor this')).toBeNull()
  })

  it('a failed save is shown, and the choice stays as it was', async () => {
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS({ apps: true }), [`GET ${B}/sites`]: SITES,
      [`PUT ${B}/phone-system/draft`]: new Response(JSON.stringify({ detail: { code: 'invalid_document', detail: 'x',
        errors: [{ path: 'users.u-ada.ring', message: 'Input should be everywhere, app or desk' }] } }), { status: 422 }) } })
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Where calls ring for Ada Front' }), 'desk')
    expect(await screen.findByRole('alert')).toHaveTextContent('Where calls ring: Input should be everywhere, app or desk')
    expect(screen.getByRole('combobox', { name: 'Where calls ring for Ada Front' })).toHaveValue('everywhere')
  })

  it('where the engine does not serve the app yet, where calls ring is not shown at all (it lands dormant)', async () => {
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS(), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Where calls ring' })).toBeNull()
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.queryByText(/can’t be changed on this phone system yet/)).toBeNull()
  })

  it('a choice the server refuses there is shown, with only the way back offered', async () => {
    let draft = { ...PS().draft, users: { ...PS().draft.users, 'u-ada': { ...PS().draft.users!['u-ada'], ring: 'app' as const } } }
    const problems = [{ path: 'users.u-ada.ring', code: 'ring_not_available', message: 'Where calls ring can’t be changed on this phone system yet.' }]
    const { calls } = renderApp(<UsersPage />, { routes: {
      [`GET ${B}/phone-system`]: () => PS({ draft, problems: draft.users['u-ada'].ring === 'app' ? problems : [] }), [`GET ${B}/sites`]: SITES,
      [`PUT ${B}/phone-system/draft`]: (body) => { draft = (body as { document: typeof draft }).document; return PS({ draft }) },
    } })
    const ada = await screen.findByRole('combobox', { name: 'Where calls ring for Ada Front' })
    expect(within(ada).getAllByRole('option').map((o) => o.textContent)).toEqual(['Everywhere', 'PhotonVox app only'])
    expect(within(screen.getByRole('combobox', { name: 'Where calls ring for Pat Pastor' })).getAllByRole('option').map((o) => o.textContent)).toEqual(['Everywhere'])
    expect(screen.getAllByText(/can’t be changed on this phone system yet/)).toHaveLength(2)    // under the choice, and in the page's note
    await userEvent.selectOptions(ada, 'everywhere')
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(1)
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    await screen.findByText(/goes to the phones when you publish: the Publish button above, or the Phone system page\./)
    expect(screen.queryByRole('combobox')).toBeNull()                                 // all everywhere again: the column goes
  })

  it('on a phone system taken over in place, where calls ring is not offered, even where the engine serves the app', async () => {
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: PS({ adopted: true, apps: true }), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Where calls ring' })).toBeNull()
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.queryByText('Everywhere')).toBeNull()
  })

  it('there, a refused choice shows the others as the engine has them (a dial string may have been set by hand)', async () => {
    const draft = { ...PS().draft, users: { ...PS().draft.users, 'u-ada': { ...PS().draft.users!['u-ada'], ring: 'desk' as const } } }
    renderApp(<UsersPage />, { me: meWith({ ...USER, capabilities: ['vox.phone_system.view'] }), routes: {
      [`GET ${B}/phone-system`]: PS({ adopted: true, apps: true, draft }), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText('Desk phone only')).toBeInTheDocument()
    expect(screen.getByText('As set on the engine')).toBeInTheDocument()
    expect(screen.queryByText('Everywhere')).toBeNull()
    expect(screen.getByText(/can’t be changed on this phone system yet/)).toBeInTheDocument()
  })

  it('a role that cannot build sees where calls ring, and the app-only note', async () => {
    const withRing = { ...PS().draft, users: { ...PS().draft.users, 'u-ada': { ...PS().draft.users!['u-ada'], ring: 'app' as const } } }
    renderApp(<UsersPage />, { me: meWith({ ...USER, capabilities: ['vox.phone_system.view'] }), routes: { [`GET ${B}/phone-system`]: PS({ draft: withRing, apps: true }), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText('PhotonVox app only')).toBeInTheDocument()
    expect(screen.getByText(APP_ONLY_VOICEMAIL)).toBeInTheDocument()
    expect(screen.getByText('Everywhere')).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.queryByText(/can’t be changed on this phone system yet/)).toBeNull()
  })

  it('a user role sees no import button, and a failed load is shown', async () => {
    renderApp(<UsersPage />, { me: meWith({ ...USER, capabilities: ['vox.phone_system.view'] }), routes: { [`GET ${B}/phone-system`]: PS(), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByText('Ada Front')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Import users' })).toBeNull()
    renderApp(<UsersPage />, { routes: { [`GET ${B}/phone-system`]: new Response(JSON.stringify({ detail: 'down' }), { status: 500 }), [`GET ${B}/sites`]: SITES } })
    expect(await screen.findByRole('alert')).toHaveTextContent('down')
  })
})

describe('the 911 queue (Photon staff)', () => {
  const ADDR = { street: '100 Main St', unit: 'Floor 2', city: 'Pittsburgh', state: 'PA', zip: '15222' }
  it('validates addresses and records the carrier’s answers', async () => {
    let open = true
    const { calls } = renderApp(<Emergency911Page />, { routes: {
      'GET /platform/emergency-locations': () => (open ? [{ id: 'l1', organization: 'Cedar Works', site_id: 's1', key: 'main', address: ADDR }] : []),
      'POST /platform/emergency-locations/l1/validate': () => { open = false; return { id: 'l1', status: 'validated' } },
      'GET /platform/911-ways': { carriers: [], organizations: [] },
      'GET /platform/carrier-requests': [
        { id: 'r1', organization: 'Cedar Works', carrier: 'htc', method: 'email', status: 'open', reference: '', created_at: 'x', sent_at: null,
          items: [{ number: '+17245550100', action: 'add', address: ADDR }, { number: '+17245550111', action: 'remove', address: null }],
          email: { subject: '911 address update r1', body: 'Please update' } },
        { id: 'r2', organization: 'Birch Co', carrier: 'htc', method: 'ticket', status: 'sent', reference: 'HTC-1', created_at: 'x', sent_at: '2026-11-13T12:00:00Z',
          items: [], email: { subject: 's', body: 'b' } }],
      'POST /platform/carrier-requests/r1/sent': { id: 'r1', status: 'sent' }, 'POST /platform/carrier-requests/r2/close': { id: 'r2', status: 'confirmed' },
      'POST /platform/carrier-requests/r1/close': new Response(JSON.stringify({ detail: 'There is no such request waiting.' }), { status: 404 }),
    } })
    expect(await screen.findByText(/100 Main St, Floor 2, Pittsburgh, PA 15222/, { selector: 'p' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Valid' }))
    expect(await screen.findByText('None waiting.')).toBeInTheDocument()
    expect(screen.getByText('Not sent yet')).toBeInTheDocument()
    expect(screen.getByText('remove +17245550111')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Ticket or note for Cedar Works'), 'HTC-9')
    await userEvent.click(screen.getByRole('button', { name: 'Sent by hand' }))
    const [first, second] = screen.getAllByRole('button', { name: 'Carrier confirmed' })
    await userEvent.click(second)
    await userEvent.click(first)
    expect(await screen.findByRole('alert')).toHaveTextContent('There is no such request waiting.')
    expect(calls.filter((c) => c.method === 'POST').map((c) => [c.path, c.body])).toEqual([
      ['/platform/emergency-locations/l1/validate', { ok: true }],
      ['/platform/carrier-requests/r1/sent', { ok: true, reference: 'HTC-9' }],
      ['/platform/carrier-requests/r2/close', { ok: true, note: '' }],
      ['/platform/carrier-requests/r1/close', { ok: true, note: 'HTC-9' }],
    ])
  })

  it('rejects an address with a note, and a request with the carrier’s reason', async () => {
    const { calls } = renderApp(<Emergency911Page />, { routes: {
      'GET /platform/emergency-locations': [{ id: 'l1', organization: 'Cedar Works', site_id: 's1', key: 'main', address: { ...ADDR, unit: '' } }],
      'POST /platform/emergency-locations/l1/validate': { id: 'l1', status: 'rejected' },
      'GET /platform/911-ways': { carriers: [], organizations: [] },
      'GET /platform/carrier-requests': [{ id: 'r1', organization: 'Cedar Works', carrier: 'htc', method: 'email', status: 'sent', reference: '', created_at: 'x', sent_at: null,
        items: [], email: { subject: 's', body: 'b' } }],
      'POST /platform/carrier-requests/r1/close': { id: 'r1', status: 'rejected' },
    } })
    await userEvent.type(await screen.findByLabelText('Note on 100 Main St, Pittsburgh, PA 15222'), 'No such street')
    await userEvent.click(screen.getByRole('button', { name: 'Not valid' }))
    await userEvent.click(screen.getByRole('button', { name: 'Carrier rejected' }))
    expect(screen.getByText(/Sent/)).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST').map((c) => c.body)).toEqual([{ ok: false, note: 'No such street' }, { ok: false, note: '' }])
    renderApp(<Emergency911Page />, { routes: { 'GET /platform/emergency-locations': [], 'GET /platform/carrier-requests': [], 'GET /platform/911-ways': { carriers: [], organizations: [] } } })
    expect(await screen.findByText('Nothing waiting for a carrier.')).toBeInTheDocument()
  })
})
