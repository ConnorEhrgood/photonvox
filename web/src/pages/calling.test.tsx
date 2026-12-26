import { cleanup, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from '../App'
import * as API from '../api/fixtures'
import type { Line, Links, MyDevice, PairingCode, TeamDevice } from '../api/types'
import { FAKE_URL, FakeGateway, fakeCalling, type FakeCalling } from '../calling/fakeEngine'
import { lockName } from '../calling/lock'
import { PRESENCE_STALE, SIGNED_OUT } from '../calling/copy'
import { FakeSource, meWith, OWNER, renderApp, USER } from '../test/helpers'

// The browser softphone through the whole app (docs/A1-PLAN.md §13.5): the real SignalingClient and CallingEngine of @photonvox/calling
// against the scripted gateway of src/calling/fakeEngine.ts, and vox-api's routes answering as they do (fakeFetch): every answer below is
// one of src/api/fixtures.ts (copied from the API's own tests, held to its source by src/api/devices.test.ts) with this test's names.

const LINE: Line = { ...API.LINE, phone_system_id: 'ps1', user: 'u-bo', extension: '201', name: 'Bo User', site_id: 's1', device_url: FAKE_URL }
const ENROLLED = (device_id: string) => ({ ...API.ENROLLED, device_id, gateway_url: FAKE_URL, line: { user: 'u-bo', extension: '201', name: 'Bo User' } })
const DEVICE_ID = '6a9e2f14-3b7c-4d18-a5e0-0000000000b0'
const DIRECTORY = { people: [{ user: 'u-ada', name: 'Ada Front', extension: '100', site_name: 'Main office' }, { user: 'u-bo', name: 'Bo User', extension: '201', site_name: 'Main office' },
  { user: 'u-cy', name: 'Cy Annex', extension: '200', site_name: 'Annex' }] }

/** The scripted gateways of this test: after it, each must have refused nothing the device sent (every frame passed the contract's guard). */
let gateways: FakeGateway[] = []
afterEach(() => {
  for (const g of gateways) expect(g.refused).toEqual([])
  gateways = []
})

/** The 911 notice comes before "Turn on calls" (December audit, APP-2): read, and confirmed. */
async function readNotice() {
  await userEvent.click(await screen.findByRole('checkbox', { name: 'I have read this' }))
}

function app(route: string, o: { f?: FakeCalling; lines?: Line[]; me?: ReturnType<typeof meWith>; routes?: Record<string, unknown>; enrolled?: boolean } = {}) {
  const f = o.f ?? fakeCalling()
  gateways.push(f.gateway)
  if (o.enrolled !== false && !o.f) f.enrolled('t1', 'u-bo', DEVICE_ID)
  const r = renderApp(<App calling={f.deps} />, {
    route, me: o.me ?? meWith(USER), bare: true,
    routes: { 'GET /tenants/t1/me/lines': { lines: o.lines ?? [LINE], gateway: true }, 'GET /tenants/t1/me/directory': DIRECTORY, ...o.routes },
  })
  return { ...r, f }
}

const nav = () => within(screen.getAllByRole('navigation')[0]).queryAllByRole('link').map((a) => a.textContent)
const available = () => screen.findByText('Available', {}, { timeout: 8000 })
const call = (name = 'Dana Whitfield') => screen.findByRole('article', { name: `Call with ${name}` }, { timeout: 8000 })

describe('who sees calling', () => {
  it('where the app is offered, every member gets Calls in the sidebar, with a line or not', async () => {
    app('/org/t1/my-phone')
    expect(await screen.findByRole('link', { name: /Calls/ })).toBeInTheDocument()
    expect(nav()).toEqual(['Calls', 'My phone'])
  })

  it('with no line yet, Calls and My phone both say so, and Calls is still in the sidebar', async () => {
    const { calls } = app('/org/t1/my-phone', { lines: [] })
    await waitFor(() => expect(calls.some((c) => c.path === '/tenants/t1/me/lines')).toBe(true))
    expect(await screen.findByText(/Your PhotonVox phone isn’t set up yet/)).toBeInTheDocument()
    expect(nav()).toEqual(['Calls', 'My phone'])
    await userEvent.click(screen.getByRole('link', { name: /Calls/ }))
    expect(await screen.findByRole('heading', { name: 'Calls' })).toBeInTheDocument()
    expect(await screen.findByText(/Your PhotonVox phone isn’t set up yet/)).toBeInTheDocument()
  })

  it('someone who can link people to extensions (an admin) is told to link themselves, not to ask their admin', async () => {
    app('/org/t1/calls', { me: meWith(OWNER), lines: [] })
    expect(await screen.findByText('Your PhotonVox phone isn’t set up yet. Link your account to your extension on the Users page.')).toBeInTheDocument()
    expect(screen.queryByText(/Ask your admin to link/)).toBeNull()
  })

  it('My phone, when the first read of the lines fails, says so in plain words with a way to try again', async () => {
    let fail = true
    const { calls } = app('/org/t1/my-phone', { routes: { 'GET /tenants/t1/me/lines': () => { if (fail) throw new Error('boom'); return { lines: [LINE], gateway: true } } } })
    expect(await screen.findByText('We couldn’t check your phone line right now.')).toBeInTheDocument()
    expect(screen.queryByText('boom')).toBeNull()
    fail = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.queryByText('We couldn’t check your phone line right now.')).toBeNull())
    expect(calls.filter((c) => c.path === '/tenants/t1/me/lines').length).toBeGreaterThanOrEqual(2)
  })

  it('a line that is not callable says why on My phone, and Calls stays in the sidebar', async () => {
    app('/org/t1/my-phone', { lines: [{ ...LINE, state: 'adopted', device_url: undefined }] })
    expect(await screen.findByText('Your organization’s phone system doesn’t offer calling from the browser yet.')).toBeInTheDocument()
    expect(nav()).toEqual(['Calls', 'My phone'])
  })

  it('Calls, with no line a device can use, says why in the lines’ own words', async () => {
    const { unmount } = app('/org/t1/calls', { enrolled: false, lines: [{ ...LINE, state: 'no_credential', device_url: undefined }] })
    expect(await screen.findByText('Calling from the browser isn’t ready for your line yet. Your admin needs to publish the phone system; it will start working then.')).toBeInTheDocument()
    unmount()
    app('/org/t1/calls', { enrolled: false, lines: [API.LINE_NOT_PUBLISHED, { ...LINE, user: 'u-two', state: 'adopted', device_url: undefined }] })
    expect(await screen.findByText('Your line was taken off the phone system, so calls can’t be made from here. Ask your admin about it.')).toBeInTheDocument()
    expect(screen.getByText('Bo User (201):')).toBeInTheDocument()       // each line with a name says whose it is
    expect(screen.getByText('Your organization’s phone system doesn’t offer calling from the browser yet.')).toBeInTheDocument()
    cleanup()
    app('/org/t1/calls', { enrolled: false, lines: [{ ...LINE, device_url: undefined }] })      // ready, but nowhere to connect
    expect(await screen.findByText('Calling from the browser isn’t set up for your line yet. Ask your admin to check the phone system’s app settings.')).toBeInTheDocument()
  })

  it('where the organization offers no app at all, there is no Calls item, and the page says so by its address', async () => {
    app('/org/t1/my-phone', { routes: { 'GET /tenants/t1/me/lines': { lines: [], gateway: false } } })
    await screen.findByRole('heading', { name: 'My phone' })
    expect(nav()).toEqual(['My phone'])
    cleanup()
    app('/org/t1/calls', { routes: { 'GET /tenants/t1/me/lines': { lines: [{ ...LINE, state: 'no_gateway', device_url: undefined }], gateway: false } } })
    expect(await screen.findByText('Calling from the browser isn’t available for your organization yet.')).toBeInTheDocument()
  })

  it('a first read of the lines that fails says so in plain words, with a way to try again; a later failed read keeps what was read', async () => {
    let fail = true
    const { calls } = app('/org/t1/calls', { routes: { 'GET /tenants/t1/me/lines': () => { if (fail) throw new Error('boom'); return { lines: [LINE], gateway: true } } } })
    expect(await screen.findByText('We couldn’t check your phone line right now.')).toBeInTheDocument()
    expect(screen.queryByText('boom')).toBeNull()
    fail = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(calls.filter((c) => c.path === '/tenants/t1/me/lines').length).toBeGreaterThanOrEqual(2))
    await waitFor(() => expect(screen.queryByText('We couldn’t check your phone line right now.')).toBeNull())
    fail = true
    await userEvent.click(screen.getByRole('link', { name: /My phone/ }))
    await screen.findByRole('heading', { name: 'My phone' })
    expect(nav()).toContain('Calls')
  })

  it('an admin keeps the Dashboard first and gets Calls right after it (no My phone)', async () => {
    app('/org/t1/calls', { me: meWith(OWNER) })
    await screen.findByRole('link', { name: /Calls/ })
    expect(nav().slice(0, 3)).toEqual(['Dashboard', 'Calls', 'Users'])
    expect(nav()).not.toContain('My phone')
  })

  it('partner staff hold no lines: nothing is asked for them, and Calls and My phone say so instead of loading', async () => {
    const partner = meWith({ ...OWNER, source: 'partner' })
    const { calls } = app('/org/t1/calls', { me: partner })
    expect(await screen.findByRole('heading', { name: 'Calls' })).toBeInTheDocument()
    expect(await screen.findByText('You have access to this organization through a partner, so no PhotonVox phone here is yours.')).toBeInTheDocument()
    expect(screen.queryByText(/Loading/)).toBeNull()
    expect(calls.some((c) => c.path.endsWith('/me/lines'))).toBe(false)
  })

  it('partner staff on My phone are told the same, and see their own devices', async () => {
    app('/org/t1/my-phone', { me: meWith({ ...OWNER, source: 'partner' }), routes: { 'GET /me/devices': { devices: [] } } })
    expect(await screen.findByText('You have access to this organization through a partner, so no PhotonVox phone here is yours.')).toBeInTheDocument()
    expect(screen.queryByText('Loading your phone…')).toBeNull()
    expect(await screen.findByText('None yet.')).toBeInTheDocument()
  })
})

describe('setting up a browser', () => {
  it('shows what 911 does here first, marked as a draft, and turns nothing on until it is confirmed', async () => {
    const { calls } = app('/org/t1/my-phone', { enrolled: false, routes: { 'GET /me/devices': { devices: [] }, 'POST /tenants/t1/me/devices': ENROLLED(DEVICE_ID) } })
    const notice = await screen.findByRole('region', { name: 'Calling 911 with this app' })
    expect(within(notice).getByText(/^In this browser, 911 is called over PhotonVox\. The operator is then sent the address registered/)).toBeInTheDocument()
    expect(within(notice).getByText('Draft text, not final (draft-2026-12-22).')).toBeInTheDocument()
    expect(within(notice).queryByText(/opens the phone's own dialer/)).toBeNull() // that is the phone app's, not a browser's
    const on = screen.getByRole('button', { name: 'Turn on calls' })
    expect(on).toBeDisabled()
    await readNotice()
    expect(on).toBeEnabled()
    // the whole of it, the phone app's part too, to read again
    expect(screen.getByText('In the PhotonVox app on a phone')).toBeInTheDocument()
    expect(screen.getByText(/^When this phone has cellular service, 911 opens the phone's own dialer\./)).toBeInTheDocument()
    await userEvent.click(on)
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({ emergency_notice: 'draft-2026-12-22' }))
  })

  it('turns calls on: the microphone, a new key, POST /me/devices, then Available', async () => {
    const f = fakeCalling()
    const { calls } = app('/org/t1/calls', { f, routes: {
      'POST /tenants/t1/me/devices': ENROLLED(DEVICE_ID),
    } })
    expect(await screen.findByText('Make and take calls in this browser.')).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'Dial' })).toBeNull()
    await readNotice()
    await userEvent.click(screen.getByRole('button', { name: 'Turn on calls' }))
    await available()
    expect(screen.getByRole('form', { name: 'Dial' })).toBeInTheDocument()
    const body = calls.find((c) => c.method === 'POST')!.body as Record<string, unknown>
    expect(body).toMatchObject({ user_key: 'u-bo', key_alg: 'ES256', platform: 'browser', label: 'Chrome on macOS' })
    expect(Object.keys(body).sort()).toEqual([...API.KEYS.enrollBody].sort()) // vox-api's EnrollIn, exactly
    expect(f.store.records.get('t1:u-bo')?.device_id).toBe(DEVICE_ID)
    expect(f.ringer.unlocks).toBeGreaterThan(0)
  })

  it('a refusal is said in vox-api’s own sentence; a full line in ours, which says who can sign a device out', async () => {
    const f = fakeCalling()
    const { unmount } = app('/org/t1/calls', { f, routes: {
      'POST /tenants/t1/me/devices': API.response(API.REFUSED.key_in_use),
    } })
    await readNotice()
    await userEvent.click(screen.getByRole('button', { name: 'Turn on calls' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("This device's key is already in use. Make a new key and try again.")
    unmount()
    // vox-api's "Sign one out first" counts phones an admin paired, which this person's own devices (My phone) never list.
    app('/org/t1/calls', { enrolled: false, routes: { 'POST /tenants/t1/me/devices': API.response(API.REFUSED.too_many_devices) } })
    await readNotice()
    await userEvent.click(screen.getByRole('button', { name: 'Turn on calls' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This line already has 10 devices. Sign out one you no longer use under Your devices on My phone, or ask your admin to sign one out.')
  })

  it('a refusal that says the line changed (its link moved) reads the lines again, and the page shows what is true now', async () => {
    let lines = [LINE]
    const { calls } = app('/org/t1/calls', { enrolled: false, routes: {
      'GET /tenants/t1/me/lines': () => ({ lines, gateway: true }),
      'POST /tenants/t1/me/devices': () => { lines = []; return API.response(API.REFUSED.not_linked) },
    } })
    await readNotice()
    await userEvent.click(screen.getByRole('button', { name: 'Turn on calls' }))
    expect(await screen.findByText(/Your PhotonVox phone isn’t set up yet/)).toBeInTheDocument()
    expect(calls.filter((c) => c.path === '/tenants/t1/me/lines').length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByRole('button', { name: 'Turn on calls' })).toBeNull()
  })

  it('a blocked microphone keeps calls off and says how to allow it; Try again turns them on', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.microphone.permission = 'denied'
    app('/org/t1/calls', { f })
    expect(await screen.findByText('The microphone is blocked for this site, so calls are off in this browser.')).toBeInTheDocument()
    expect(screen.getByText(/set Microphone to Allow/)).toBeInTheDocument()
    expect(f.gateway.urls).toEqual([])
    f.microphone.answer = 'granted'
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await available()
  })

  it('a microphone refused while setting up shows the same help, and nothing is enrolled', async () => {
    const f = fakeCalling()
    f.microphone.answer = 'denied'
    const { calls } = app('/org/t1/calls', { f })
    await readNotice()
    await userEvent.click(screen.getByRole('button', { name: 'Turn on calls' }))
    expect(await screen.findByText(/The microphone is blocked for this site/)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('a gateway this build does not allow says so (a CSP mismatch made visible)', async () => {
    const f = fakeCalling({ origins: ['wss://other.example'] })
    app('/org/t1/calls', { f })
    expect(await screen.findByText('Calling isn’t available in this build.')).toBeInTheDocument()
  })

  it('a key store another tab upgraded offers a reload', async () => {
    const f = fakeCalling()
    f.store.fail = Object.assign(new Error('version'), { name: 'VersionError' })
    app('/org/t1/calls', { f })
    expect(await screen.findByText(/PhotonVox was updated in another tab/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
  })
})

describe('calls', () => {
  it('an incoming call is answered, shows its time and controls, and ends in this session’s recent calls', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    const id = f.gateway.ring()
    const card = await call()
    expect(within(card).getByRole('status')).toHaveTextContent('Incoming call')
    expect(f.ringer.tone).toBe('ring')
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await waitFor(() => expect(within(card).getByRole('status')).toHaveTextContent(/^0:0\d/))
    expect(f.gateway.received.some((m) => m.type === 'answer' && m.body.call_id === id)).toBe(true)
    await userEvent.click(within(card).getByRole('button', { name: 'Mute' }))
    expect(within(card).getByRole('button', { name: 'Unmute' })).toHaveAttribute('aria-pressed', 'true')
    expect(f.media.made[0].muted).toBe(true)
    await userEvent.click(within(card).getByRole('button', { name: 'Keypad' }))
    await userEvent.click(within(within(card).getByRole('group', { name: 'Keypad' })).getByRole('button', { name: '5' }))
    await waitFor(() => expect(f.media.made[0].digits).toEqual(['5']))
    await userEvent.click(within(card).getByRole('button', { name: 'Hold' }))
    await waitFor(() => expect(within(card).getByRole('status')).toHaveTextContent('On hold'))
    await userEvent.click(within(card).getByRole('button', { name: 'Resume' }))
    await waitFor(() => expect(within(card).getByRole('button', { name: 'Hold' })).toBeInTheDocument())
    await userEvent.click(within(card).getByRole('button', { name: 'Hang up' }))
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    expect(await within(recent).findByText(/Incoming · .* · You hung up\./)).toBeInTheDocument()
    expect(f.gateway.refused).toEqual([])
  })

  it('a declined call and a missed call are said as such', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    f.gateway.ring()
    await userEvent.click(within(await call()).getByRole('button', { name: 'Decline' }))
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    expect(await within(recent).findByText(/Declined\./)).toBeInTheDocument()
    const id = f.gateway.ring({ number: '+17245550123' })
    await call('(724) 555-0123')
    f.gateway.cancel(id, 'caller_gone')
    expect(await within(recent).findByText(/Missed call\./)).toBeInTheDocument()
  })

  it('dials from the keypad or a pasted number, and calls back from recent calls', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    const dial = screen.getByRole('form', { name: 'Dial' })
    const pad = within(dial).getByRole('group', { name: 'Keypad' })
    for (const k of ['2', '0', '3']) await userEvent.click(within(pad).getByRole('button', { name: k }))
    await userEvent.click(within(pad).getByRole('button', { name: '9' }))
    await userEvent.click(within(dial).getByRole('button', { name: 'Delete' }))
    expect(within(dial).getByLabelText('Number to call')).toHaveValue('203')
    await userEvent.click(within(dial).getByRole('button', { name: 'Call' }))
    const card = await call('203')
    await waitFor(() => expect(within(card).getByRole('status')).toHaveTextContent(/^0:0\d/))
    await userEvent.click(within(card).getByRole('button', { name: 'Hang up' }))
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    await within(recent).findByText(/Outgoing · .* · You hung up\./)
    await userEvent.click(within(recent).getByRole('button', { name: 'Call 203 back' }))
    await call('203')
    expect(f.gateway.received.filter((m) => m.type === 'call').map((m) => (m.body as { to: string }).to)).toEqual(['203', '203'])
    await userEvent.type(within(dial).getByLabelText('Number to call'), 'tel:+1 (724) 555-0100')
    await userEvent.click(within(dial).getByRole('button', { name: 'Call' }))
    await call('(724) 555-0100')
    await userEvent.type(within(dial).getByLabelText('Number to call'), 'abc')
    await userEvent.click(within(dial).getByRole('button', { name: 'Call' }))
    expect(within(dial).getByRole('alert')).toHaveTextContent('Enter a number or extension to call.')
  })

  it('blind transfer to a colleague from the directory', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    f.gateway.ring()
    const card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await userEvent.click(await within(card).findByRole('button', { name: 'Transfer' }))
    const dialog = await screen.findByRole('dialog', { name: 'Transfer Dana Whitfield' })
    expect(await within(dialog).findByText('Cy Annex')).toBeInTheDocument()
    expect(within(dialog).queryByText('Bo User')).toBeNull() // not yourself
    await userEvent.type(within(dialog).getByLabelText('Name, extension or number'), 'ada')
    expect(within(dialog).queryByText('Cy Annex')).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: /Ada Front/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Transfer now' }))
    expect(await within(screen.getByRole('region', { name: 'Recent calls' })).findByText(/Transferred\./)).toBeInTheDocument()
    expect(f.gateway.received.find((m) => m.type === 'transfer')?.body).toMatchObject({ to: '100' })
  })

  // P6b: the gateway acks a transfer with its result. A refusal keeps the call and says why on it; a failure whose call had already ended
  // shows in Recent calls, where the call goes at once (the review found it read "They hung up.").
  it('a transfer that fails says so: on the call when it stays, in Recent calls when it had already ended', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    const transfer = async (card: HTMLElement) => {
      await userEvent.click(await within(card).findByRole('button', { name: 'Transfer' }))
      const dialog = await screen.findByRole('dialog')
      await userEvent.type(within(dialog).getByLabelText('Name, extension or number'), '9005550100')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Transfer now' }))
    }
    f.gateway.transferResult = 'refused'
    f.gateway.ring()
    let card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await transfer(card)
    expect(await within(card).findByText('The transfer didn’t go through. That number can’t be called from your line.')).toBeInTheDocument()
    await waitFor(() => expect(within(card).getByRole('button', { name: 'Hold' })).toBeInTheDocument())
    await userEvent.click(within(card).getByRole('button', { name: 'Hang up' }))
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    await within(recent).findByText(/You hung up\./)

    f.gateway.transferResult = 'gone'
    f.gateway.ring()
    card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await transfer(card)
    expect(await within(recent).findByText(/The transfer didn’t go through\. The call had already ended\./)).toBeInTheDocument()
  })

  it('attended transfer: talk first, then complete it; or cancel and get the caller back', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    f.gateway.ring()
    const card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    const talkFirst = async () => {
      await userEvent.click(await within(card).findByRole('button', { name: 'Transfer' }))
      const dialog = await screen.findByRole('dialog')
      await userEvent.type(within(dialog).getByLabelText('Name, extension or number'), '200')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Talk first' }))
      return call('Cy Annex') // 200, named from the directory
    }
    let consult = await talkFirst()
    expect(within(consult).getByText('Talking first, before a transfer')).toBeInTheDocument()
    await waitFor(() => expect(within(card).getByRole('status')).toHaveTextContent('On hold'))
    expect(within(card).getByText('On hold for a transfer')).toBeInTheDocument()
    await userEvent.click(within(consult).getByRole('button', { name: 'Cancel transfer' }))
    await waitFor(() => expect(within(card).getByRole('button', { name: 'Hold' })).toBeInTheDocument())
    consult = await talkFirst()
    await userEvent.click(await within(consult).findByRole('button', { name: 'Complete transfer' }))
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    await waitFor(() => expect(within(recent).getAllByText(/Transferred\./)).toHaveLength(2))
    expect(f.gateway.received.filter((m) => m.type === 'transfer').map((m) => m.body)).toEqual([expect.objectContaining({ replaces: expect.any(String) })])
  })

  it('park says the slot', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    f.gateway.ring()
    const card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await userEvent.click(await within(card).findByRole('button', { name: 'Park' }))
    expect(await within(screen.getByRole('region', { name: 'Recent calls' })).findByText(/Parked in 5901\./)).toBeInTheDocument()
  })

  it('a gateway without hold, transfer or park offers none of them', async () => {
    const f = fakeCalling({ gateway: { features: [] } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    await available()
    f.gateway.ring()
    const card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await within(card).findByRole('button', { name: 'Mute' })
    for (const name of ['Hold', 'Transfer', 'Park']) expect(within(card).queryByRole('button', { name })).toBeNull()
  })

  it('911 is placed at once even with calls off, under an Emergency call banner, and says the microphone is not working', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.microphone.permission = 'denied'
    app('/org/t1/calls', { f })
    await screen.findByText(/The microphone is blocked/)
    const dial = screen.getByRole('form', { name: 'Dial' })
    await userEvent.type(within(dial).getByLabelText('Number to call'), '202')
    expect(within(dial).getByRole('button', { name: 'Call' })).toBeDisabled()
    expect(within(dial).getByText(/a 911 operator can’t hear you\. In an emergency, use another phone/)).toBeInTheDocument()
    await userEvent.clear(within(dial).getByLabelText('Number to call'))
    await userEvent.type(within(dial).getByLabelText('Number to call'), '9911')
    await userEvent.click(within(dial).getByRole('button', { name: 'Call 911' }))
    expect(await screen.findByText(/Emergency call/, { selector: 'strong' })).toBeInTheDocument()
    const card = await call('911')
    expect(within(card).getByText('Emergency call')).toBeInTheDocument()
    expect(await within(card).findByText(/^The 911 operator can’t hear you.*Call 911 from another phone if you can/)).toBeInTheDocument()
    expect(screen.queryByText(/in progress\. Stay on the line/)).toBeNull()                    // the banner does not say otherwise
    expect(within(card).queryByRole('button', { name: 'Hold' })).toBeNull()
  })

  it('the gateway’s line state shows: offline while the registry is stale', async () => {
    const f = fakeCalling({ gateway: { line: { state: 'unavailable', reason: 'registry_stale' } as never } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    expect(await screen.findByText(/calls from this browser are paused/)).toBeInTheDocument()
    expect(screen.getByText(/In an emergency, use another phone: a 911 call from here may not go through/)).toBeInTheDocument()
    expect(screen.getAllByText('Offline').length).toBeGreaterThan(0)
  })
})

describe('the session ends', () => {
  it('signed out (4410): the key is deleted, and the page says so and offers to set up again', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    f.gateway.signOut()
    expect(await screen.findByText(SIGNED_OUT, {}, { timeout: 8000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Set up again' })).toBeInTheDocument()
    await waitFor(() => expect(f.store.records.size).toBe(0))
  })

  it('signed out by somebody else: every page says that this browser no longer rings or calls 911, also after signing in again, until it is set up or dismissed', async () => {
    const routes = { 'GET /me/devices': { devices: [] } }
    const banner = () => screen.queryAllByRole('alert').find((x) => x.textContent?.includes(SIGNED_OUT))
    const { f, unmount } = app('/org/t1/my-phone', { routes })
    await waitFor(() => expect(screen.getAllByText('Available').length).toBeGreaterThan(0), { timeout: 5000 })
    expect(banner()).toBeUndefined()
    f.gateway.signOut()
    await waitFor(() => expect(banner()).toBeDefined(), { timeout: 5000 })
    expect(SIGNED_OUT).toMatch(/911 included/)
    await waitFor(() => expect(f.store.records.size).toBe(0))
    unmount()                                     // on to PhotonID, and back: the key is gone, and nothing else would say why it is quiet here
    app('/org/t1/my-phone', { enrolled: false, routes })
    await waitFor(() => expect(banner()).toBeDefined(), { timeout: 5000 })
    await userEvent.click(within(banner()!).getByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(banner()).toBeUndefined())
    expect(await screen.findByRole('button', { name: 'Turn on calls' }, { timeout: 5000 })).toBeInTheDocument()
    expect(localStorage.getItem('pv.signed-out')).toBeNull()
  })

  it('another tab has the device: "Use here" takes it', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.locks.elsewhere.add(lockName(DEVICE_ID))
    app('/org/t1/calls', { f })
    expect(await screen.findByText('Calls are open in another tab.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Use here' }))
    await available()
    expect(f.locks.holds(lockName(DEVICE_ID))).toBe(true)
  })

  it('a call rings on every page, through the banner, and can be answered and hung up there', async () => {
    const { f } = app('/org/t1/my-phone', { routes: { 'GET /me/devices': { devices: [] } } })
    await available()
    f.gateway.ring()
    const banner = await screen.findByRole('alert')
    expect(banner).toHaveTextContent('Incoming call from Dana Whitfield')
    await userEvent.click(within(banner).getByRole('button', { name: 'Answer' }))
    const bars = document.querySelector('.pv-callbars') as HTMLElement
    await userEvent.click(await within(bars).findByRole('button', { name: 'Mute' }))
    expect(await within(bars).findByRole('button', { name: 'Unmute' })).toBeInTheDocument()
    expect(within(bars).getByRole('status')).toHaveTextContent(/Dana Whitfield \(724\) 555-0199 · 0:0\d · Muted/)
    expect(within(bars).getByRole('link', { name: 'Calls' })).toHaveAttribute('href', '/org/t1/calls')
    await userEvent.click(within(bars).getByRole('button', { name: 'Hang up' }))
    await waitFor(() => expect(document.querySelector('.pv-callbars')).toBeNull())
  })

  it('sound that the browser keeps off is offered from the banner', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.ringer.isLocked = true
    app('/org/t1/my-phone', { f, routes: { 'GET /me/devices': { devices: [] } } })
    await available()
    await userEvent.click(await screen.findByRole('button', { name: 'Click to turn on sound for incoming calls' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Click to turn on sound for incoming calls' })).toBeNull())
  })
})

/** One of your devices (GET /me/devices). */
const dev = (o: Partial<MyDevice>): MyDevice => ({
  ...API.MY_DEVICES.devices[0], id: DEVICE_ID, user: 'u-bo', site_id: 's1', person_id: 'p1', model: 'Chrome on macOS', app_version: '0.1.0',
  label: 'Chrome on macOS', created_at: '2026-12-10T09:00:00Z', tenant_id: 't1', ...o,
})
/** A device of the organization (GET /tenants/{tid}/devices): no organization, the person's name. */
const teamDev = (o: Partial<TeamDevice>): TeamDevice => ({ ...API.TEAM_DEVICES.devices[0], id: DEVICE_ID, user: 'u-bo', site_id: 's1', person_id: 'p2', person_name: 'Bo User', ...o })

describe('My phone', () => {
  it('says beside a phone that it can’t ring, to its person', async () => {
    app('/org/t1/my-phone', { routes: { 'GET /me/devices': { devices: [
      dev({ id: 'd2', label: 'Bo’s Pixel', platform: 'android', wake: 'fcm', ring: { problems: ['notifications'], checked_at: new Date().toISOString() } }),
      dev({ id: 'd3', label: 'Old phone', platform: 'android', wake: 'fcm', unwakeable_at: '2026-12-22T10:00:00Z' })] } } })
    expect((await screen.findByText('Bo’s Pixel')).closest('td')).toHaveTextContent('Can’t ring Calls make no sound: notifications are off for the app.')
    expect(screen.getByText('Old phone').closest('td')).toHaveTextContent('Can’t be woken It rings only while the app is open.')
  })

  it('lists your lines and devices, marks this browser, and signs devices out', async () => {
    let devices = [dev({}), dev({ id: 'd2', label: '', model: '', platform: 'ios', last_seen_at: new Date().toISOString() }), dev({ id: 'd3', state: 'signed_out' })]
    const { f, calls } = app('/org/t1/my-phone', { routes: {
      'GET /me/devices': () => ({ devices }),
      'DELETE /me/devices/d2': () => { devices = devices.filter((d) => d.id !== 'd2'); return API.SIGNED_OUT },
      [`DELETE /me/devices/${DEVICE_ID}`]: () => { devices = devices.filter((d) => d.id !== DEVICE_ID); return API.SIGNED_OUT },
    } })
    await available()
    expect(screen.getByText('Where calls ring: Everywhere. Your admin sets this.')).toBeInTheDocument()
    const table = await screen.findByRole('table')
    expect(within(table).getAllByRole('row')).toHaveLength(3) // the heading and two active devices
    expect(within(table).getByText('This browser')).toBeInTheDocument()
    expect(within(table).getByText('iPhone app', { selector: 'strong' })).toBeInTheDocument()
    expect(within(table).getByText('just now')).toBeInTheDocument()
    await userEvent.click(within(within(table).getAllByRole('row')[2]).getByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(within(table).getAllByRole('row')).toHaveLength(2))
    await userEvent.click(within(table).getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByText('Make and take calls in this browser.')).toBeInTheDocument()
    expect(f.store.records.size).toBe(0)
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/me/devices/d2', `/me/devices/${DEVICE_ID}`])
    expect(await screen.findByText('None yet.')).toBeInTheDocument()
  })

  it('a sign-out that fails says why; a 404 (no longer yours, or gone) just reads the list again', async () => {
    let devices = [dev({ id: 'd2' })]
    let answer: () => unknown = () => { throw new TypeError('network down') }
    const { calls } = app('/org/t1/my-phone', { routes: {
      'GET /me/devices': () => ({ devices }),
      'DELETE /me/devices/d2': () => answer(),
    } })
    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Can’t reach the server.')
    answer = () => { devices = []; return API.response(API.REFUSED.not_found) }
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByText('None yet.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(calls.filter((c) => c.path === '/me/devices')).toHaveLength(2)
  })

  it('a line no longer published, or waiting for a publish, says so in its own words', async () => {
    app('/org/t1/my-phone', { enrolled: false, lines: [{ ...API.LINE_NOT_PUBLISHED, user: 'u-old' }, { ...LINE, user: 'u-new', state: 'no_credential', device_url: undefined }],
      routes: { 'GET /me/devices': { devices: [] } } })
    expect(await screen.findByText('A line no longer on the phone system')).toBeInTheDocument()
    expect(screen.getByText('Your line was taken off the phone system, so calls can’t be made from here. Ask your admin about it.')).toBeInTheDocument()
    expect(screen.getByText('Calling from the browser isn’t ready for your line yet. Your admin needs to publish the phone system; it will start working then.')).toBeInTheDocument()
  })
})

// ---- admins: the app on the Users page ----

const PS = {
  id: 'ps1', status: 'ready', domain: 'k3x9q2.sip.photoninfra.xyz', instance: 'colo-a', published_version: 3, adopted: false, apps: true, draft_updated_at: '2026-11-13T12:00:00Z',
  draft: { version: 1, users: { 'u-ada': { name: 'Ada Front', site: 's1', extension: '100', ring: 'app' }, 'u-bo': { name: 'Bo User', site: 's1', extension: '201', ring: 'app' },
    'u-new': { name: 'New Hire', site: 's1', extension: '202' } } },
  problems: [], drift: { checked_at: null, changed: 0, missing: 0, extra: [] },
}
const [ROW, LINKED_ROW] = [API.LINKS.users[0], API.LINKS_LINKED.users[0]]
const LINKS: Links = {
  users: [
    { ...ROW, user: 'u-ada', name: 'Ada Front', extension: '100', site_id: 's1', email: 'ada@example.com', suggested: [{ person_id: 'p1', name: 'Ada Owner', email: 'ada@example.com' }] },
    { ...LINKED_ROW, user: 'u-bo', name: 'Bo User', extension: '201', site_id: 's1', email: null,
      link: { ...LINKED_ROW.link!, person_id: 'p2', name: 'Bo User', email: 'bo@example.com', linked_by: 'Ada Owner' } },
  ],
  people: [{ person_id: 'p1', name: 'Ada Owner', email: 'ada@example.com' }, { person_id: 'p2', name: 'Bo User', email: 'bo@example.com' }],
}
const CODES: PairingCode[] = [{ ...API.CODE, id: 'c1', user: 'u-bo', created_by: 'Ada Owner', created_at: '2026-12-12T09:00:00Z', expires_at: '2026-12-12T09:15:00Z' }]
const NEW_CODE = (id: string, ms: number) => ({ ...API.NEW_CODE, id, code: 'K7QD-3MWX', payload: 'https://vox.test/pair#K7QD3MWX', expires_at: new Date(Date.now() + ms).toISOString(), expires_in: Math.round(ms / 1000) })
const LINKED = (user: string, person_id: string) => ({ ...API.LINKED, user, person_id })
const CANCELED = (id: string) => ({ ...CODES[0], id, canceled_at: new Date().toISOString() })

function users(me = meWith(OWNER), extra: Record<string, unknown> = {}) {
  return app('/org/t1/users', { me, enrolled: false, lines: [], routes: {
    'GET /tenants/t1/phone-system': PS, 'GET /tenants/t1/sites': [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'America/New_York' }],
    'GET /tenants/t1/phone-system/links': LINKS, 'GET /tenants/t1/devices': { devices: [teamDev({})] },
    'GET /tenants/t1/phone-system/pairing-codes': { codes: CODES }, ...extra,
  } })
}

describe('the app on the Users page', () => {
  it('shows each user’s link and devices, and narrows the app-only note to people with no device', async () => {
    users()
    const table = await screen.findByRole('table')
    expect(await within(table).findByText('PhotonVox app')).toBeInTheDocument()
    const row = (name: string) => within(table).getByText(name, { selector: 'strong' }).closest('tr') as HTMLElement
    expect(within(row('Ada Front')).getByText(/Not linked · suggested: Ada Owner/)).toBeInTheDocument()
    expect(within(row('Ada Front')).getByText(/Calls will go/)).toBeInTheDocument() // app only, and no device
    expect(within(row('Bo User')).getByText(/1 device/)).toBeInTheDocument()
    expect(within(row('Bo User')).queryByText(/Calls will go/)).toBeNull() // app only, with a device
    expect(within(row('New Hire')).getByText('Publish first')).toBeInTheDocument()
  })

  it('links all suggested people, one request each', async () => {
    const { calls } = users(meWith(OWNER), { 'PUT /tenants/t1/phone-system/users/u-ada/link': LINKED('u-ada', 'p1') })
    await userEvent.click(await screen.findByRole('button', { name: 'Link all suggested (1)' }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'PUT').map((c) => [c.path, c.body])).toEqual([['/tenants/t1/phone-system/users/u-ada/link', { person_id: 'p1' }]]))
  })

  it('manages one user: link, unlink, sign a device out, and pair a phone with a one-time code', async () => {
    const { calls } = users(meWith(OWNER), {
      'PUT /tenants/t1/phone-system/users/u-ada/link': LINKED('u-ada', 'p1'), 'DELETE /tenants/t1/phone-system/users/u-bo/link': { ...API.UNLINKED, user: 'u-bo' },
      [`DELETE /tenants/t1/devices/${DEVICE_ID}`]: { ...API.REVOKED, id: DEVICE_ID, user: 'u-bo' }, 'DELETE /tenants/t1/phone-system/pairing-codes/c1': CANCELED('c1'),
      'DELETE /tenants/t1/phone-system/pairing-codes/c2': CANCELED('c2'),
      'POST /tenants/t1/phone-system/users/u-bo/pairing-codes': NEW_CODE('c2', 900_000),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Manage the PhotonVox app for Ada Front' }))
    let dialog = await screen.findByRole('dialog', { name: 'PhotonVox app: Ada Front (100)' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Link Ada Owner' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    await userEvent.click(screen.getByRole('button', { name: 'Manage the PhotonVox app for Bo User' }))
    dialog = await screen.findByRole('dialog', { name: 'PhotonVox app: Bo User (201)' })
    expect(within(dialog).getByText(/Linked to/)).toHaveTextContent('Linked to Bo User (bo@example.com), by Ada Owner.')
    expect(within(dialog).getByRole('button', { name: 'Link' })).toBeDisabled()
    await userEvent.selectOptions(within(dialog).getByLabelText('Link to'), 'p1')
    expect(within(dialog).getByRole('button', { name: 'Link' })).toBeEnabled()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Unlink' }))
    await userEvent.click(within(within(dialog).getByRole('region', { name: 'Devices' })).getByRole('button', { name: 'Sign out' }))
    expect(within(dialog).getByText(/A code starting/)).toHaveTextContent('A code starting K7, made by Ada Owner, is waiting')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel code' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Pair a phone' }))
    const pair = await screen.findByRole('dialog', { name: 'Pair a phone for Bo User' })
    expect(within(pair).getByLabelText('Pairing code')).toHaveTextContent('K7QD-3MWX')
    expect(within(pair).getByText('https://vox.test/pair#K7QD3MWX')).toBeInTheDocument()
    expect(within(pair).getByRole('timer')).toHaveTextContent(/Expires in 1[45]:\d\d/)
    await userEvent.click(within(pair).getByRole('button', { name: 'Cancel code' }))
    expect(await screen.findByRole('dialog', { name: 'PhotonVox app: Bo User (201)' })).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual([
      '/tenants/t1/phone-system/users/u-bo/link', `/tenants/t1/devices/${DEVICE_ID}`, '/tenants/t1/phone-system/pairing-codes/c1', '/tenants/t1/phone-system/pairing-codes/c2',
    ])
  })

  it('a refused pairing code says why, and an expired code says so', async () => {
    users(meWith(OWNER), {
      'POST /tenants/t1/phone-system/users/u-bo/pairing-codes': API.response(API.REFUSED.suspended),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Manage the PhotonVox app for Bo User' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Pair a phone' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(String((API.REFUSED.suspended.body.detail as { detail: string }).detail))
  })

  it('a code refused for too many in an hour says so; any refusal reads the lists again', async () => {
    const { calls } = users(meWith(OWNER), {
      'POST /tenants/t1/phone-system/users/u-bo/pairing-codes': () => API.response(API.REFUSED.too_many),
      'DELETE /tenants/t1/phone-system/users/u-bo/link': () => API.response(API.REFUSED.not_found), // unlinked meanwhile by another admin
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Manage the PhotonVox app for Bo User' }))
    const dialog = await screen.findByRole('dialog')
    const reads = () => calls.filter((c) => c.path === '/tenants/t1/phone-system/links').length
    const before = reads()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Pair a phone' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Too many pairing codes were made in this organization in the last hour. Try again later.')
    await waitFor(() => expect(reads()).toBe(before + 1))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Unlink' }))
    await waitFor(() => expect(within(dialog).getByRole('alert')).toHaveTextContent('This is not here any more'))
    await waitFor(() => expect(reads()).toBe(before + 2))
  })

  it('where the engine does not serve the app, or the phone system was taken over in place, no phone can be paired (vox-api refuses every code)', async () => {
    for (const ps of [{ ...PS, apps: false }, { ...PS, adopted: true }]) {
      const { calls, unmount } = users(meWith(OWNER), { 'GET /tenants/t1/phone-system': ps })
      await userEvent.click(await screen.findByRole('button', { name: 'Manage the PhotonVox app for Bo User' }))
      const dialog = await screen.findByRole('dialog')
      expect(within(dialog).queryByRole('button', { name: 'Pair a phone' })).toBeNull()
      expect(within(dialog).getByText('The PhotonVox app isn’t available on this phone system yet, so no phone can be paired.')).toBeInTheDocument()
      expect(within(dialog).getByRole('button', { name: 'Link' })).toBeInTheDocument() // links and devices are managed ahead of it
      expect(calls.some((c) => c.method === 'POST')).toBe(false)
      unmount()
    }
  })

  it('needs vox.phone.enroll: a viewer sees no app column and nothing is asked for', async () => {
    const viewer = { ...OWNER, role: 'user' as const, capabilities: ['vox.phone_system.view', 'vox.self.manage'] }
    const { calls } = users(meWith(viewer))
    await screen.findByRole('table')
    expect(screen.queryByText('PhotonVox app')).toBeNull()
    expect(calls.some((c) => c.path.includes('/links') || c.path.endsWith('/devices') || c.path.includes('pairing-codes'))).toBe(false)
  })

  it('a plain user is not shown the Users page at all', async () => {
    app('/org/t1/users', { lines: [] })
    expect(await screen.findByText('Your role doesn’t include this page.')).toBeInTheDocument()
  })
})

describe('more of the softphone', () => {
  afterEach(() => { vi.unstubAllEnvs() })

  it('a call’s timer and the banner’s count every second', async () => {
    const { f } = app('/org/t1/my-phone', { routes: { 'GET /me/devices': { devices: [] } } })
    await available()
    f.gateway.ring()
    const banner = await screen.findByRole('alert')
    await userEvent.click(within(banner).getByRole('button', { name: 'Answer' }))
    const bars = document.querySelector('.pv-callbars') as HTMLElement
    await waitFor(() => expect(within(bars).getByRole('status')).toHaveTextContent('· 0:01'), { timeout: 8000 })
    await userEvent.click(within(bars).getByRole('link', { name: 'Calls' }))
    const card = await call()
    const first = within(card).getByRole('status').textContent
    await waitFor(() => expect(within(card).getByRole('status').textContent).not.toBe(first), { timeout: 8000 })
  })

  it('a call can be declined from the banner', async () => {
    const { f } = app('/org/t1/my-phone', { routes: { 'GET /me/devices': { devices: [] } } })
    await available()
    f.gateway.ring()
    await userEvent.click(within(await screen.findByRole('alert')).getByRole('button', { name: 'Decline' }))
    await waitFor(() => expect(f.gateway.received.some((m) => m.type === 'decline')).toBe(true))
  })

  it('after a sign-out, "Set up again" makes a new device', async () => {
    const { f } = app('/org/t1/calls', { routes: {
      'POST /tenants/t1/me/devices': ENROLLED('6a9e2f14-3b7c-4d18-a5e0-0000000000b1'),
    } })
    await available()
    f.gateway.signOut()
    await userEvent.click(await screen.findByRole('button', { name: 'Set up again' }, { timeout: 8000 }))
    await available()
    expect(f.store.records.get('t1:u-bo')?.device_id).toBe('6a9e2f14-3b7c-4d18-a5e0-0000000000b1')
  })

  it('with two lines, the dialer asks which one to call from', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.enrolled('t1', 'u-desk', '6a9e2f14-3b7c-4d18-a5e0-0000000000d0')
    app('/org/t1/calls', { f, lines: [LINE, { ...LINE, user: 'u-desk', extension: '100', name: 'Front desk' }] })
    await waitFor(() => expect(screen.getAllByText('Available')).toHaveLength(2), { timeout: 8000 })
    const dial = screen.getByRole('form', { name: 'Dial' })
    await userEvent.selectOptions(within(dial).getByLabelText('Call from'), 't1:u-desk')
    expect(within(dial).getByLabelText('Call from')).toHaveValue('t1:u-desk')
  })

  it('a transfer target that is not a number is refused in words', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    f.gateway.ring()
    const card = await call()
    await userEvent.click(within(card).getByRole('button', { name: 'Answer' }))
    await userEvent.click(await within(card).findByRole('button', { name: 'Transfer' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Name, extension or number'), '+')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Transfer now' }))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Enter a number or extension to call.')
  })

  it('this browser cannot be signed out during a 911 call', async () => {
    app('/org/t1/calls', { routes: { 'GET /me/devices': { devices: [dev({})] } } })
    await available()
    await userEvent.type(within(screen.getByRole('form', { name: 'Dial' })).getByLabelText('Number to call'), '911')
    await userEvent.click(screen.getByRole('button', { name: 'Call 911' }))
    await call('911')
    await userEvent.click(screen.getByRole('link', { name: 'My phone' }))
    const table = await screen.findByRole('table')
    expect(within(table).getByRole('button', { name: 'Sign out' })).toBeDisabled()
  })

  it('the Calls page offers to turn sound on', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.ringer.isLocked = true
    app('/org/t1/calls', { f })
    await userEvent.click(await screen.findByRole('button', { name: 'Click to turn on sound for incoming calls' }, { timeout: 8000 }))
    expect(f.ringer.unlocks).toBe(1)
  })

  it('a development build with VITE_FAKE_CALLING loads the fake (and the page waits for it)', async () => {
    vi.stubEnv('VITE_FAKE_CALLING', '1')
    renderApp(<App />, { route: '/org/t1/calls', me: meWith(USER), bare: true, routes: { 'GET /tenants/t1/me/lines': { lines: [LINE], gateway: true } } })
    // The fake's module loads while the sign-in does (the provider sits above it); then the fake, against the build's own (empty) gateway list.
    expect(await screen.findByText('Calling isn’t available in this build.')).toBeInTheDocument()
  })

  it('an admin links a chosen person, closes the pairing code, and sees a failed "link all" said', async () => {
    const { calls } = users(meWith(OWNER), {
      'PUT /tenants/t1/phone-system/users/u-ada/link': API.response(API.REFUSED.not_a_member),
      'PUT /tenants/t1/phone-system/users/u-bo/link': LINKED('u-bo', 'p1'),
      'POST /tenants/t1/phone-system/users/u-bo/pairing-codes': NEW_CODE('c2', 1500),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Link all suggested (1)' }))
    expect(await screen.findByText('Only a member of this organization can be linked to a phone user (not partner staff).')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Manage the PhotonVox app for Bo User' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.selectOptions(within(dialog).getByLabelText('Link to'), 'p1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Link' }))
    await waitFor(() => expect(calls.find((c) => c.path === '/tenants/t1/phone-system/users/u-bo/link')?.body).toEqual({ person_id: 'p1' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Pair a phone' }))
    const pair = await screen.findByRole('dialog', { name: 'Pair a phone for Bo User' })
    await waitFor(() => expect(within(pair).getByRole('alert')).toHaveTextContent('Expired'), { timeout: 8000 })
    await userEvent.click(within(pair).getByRole('button', { name: 'Done' }))
    expect(await screen.findByRole('dialog', { name: 'PhotonVox app: Bo User (201)' })).toBeInTheDocument()
  })
})


// ---- review fixes (2026-12-12) ----

describe('the softphone after review', () => {
  it('"Turn on calls" says where calls will ring, as the line’s ring setting says', async () => {
    app('/org/t1/calls', { enrolled: false, lines: [{ ...LINE, ring: 'desk' }] })
    expect(await screen.findByText(/Calls to your extension ring only on your desk phone/)).toBeInTheDocument()
    expect(screen.queryByText(/as well as on your desk phone/)).toBeNull()
  })

  it('an app-only line is told it does not ring a desk phone', async () => {
    app('/org/t1/calls', { enrolled: false, lines: [{ ...LINE, ring: 'app' }] })
    expect(await screen.findByText(/ring here while this page is open, not on a desk phone/)).toBeInTheDocument()
  })

  it('an incoming call is never named from the directory; a call you make to an extension is', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    const id = f.gateway.ring({ number: '100' }) // an outside caller can send an extension's number
    const card = await screen.findByRole('article', { name: 'Call with 100' }, { timeout: 8000 })
    expect(within(card).queryByText('Ada Front')).toBeNull()
    await userEvent.click(within(card).getByRole('button', { name: 'Decline' }))
    await waitFor(() => expect(f.gateway.received.some((m) => m.type === 'decline' && m.body.call_id === id)).toBe(true))
    const dial = screen.getByRole('form', { name: 'Dial' })
    await userEvent.type(within(dial).getByLabelText('Number to call'), '100')
    await userEvent.click(within(dial).getByRole('button', { name: 'Call' }))
    expect(await call('Ada Front')).toBeInTheDocument()
  })

  it('a 911 call in recent calls offers no "Call back": 911 goes from the dialer only', async () => {
    const { f } = app('/org/t1/calls')
    await available()
    await userEvent.type(within(screen.getByRole('form', { name: 'Dial' })).getByLabelText('Number to call'), '911')
    await userEvent.click(screen.getByRole('button', { name: 'Call 911' }))
    await userEvent.click(within(await call('911')).getByRole('button', { name: 'Hang up' }))
    const id = f.gateway.ring({ number: '+17245550123' })
    await call('(724) 555-0123')
    f.gateway.cancel(id, 'caller_gone')
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    await within(recent).findByText(/Missed call\./)
    await within(recent).findByText(/Outgoing · .* · You hung up\./)
    expect(within(recent).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual(['Call (724) 555-0123 back'])
  })

  it('a person linked in two organizations: names come from the line’s own organization, and "Call back" uses the call’s own line', async () => {
    const f = fakeCalling()
    const URL2 = `${FAKE_URL}2`
    const g2 = new FakeGateway()
    gateways.push(f.gateway, g2)
    const deps = { ...f.deps, transport: { open: (url: string, p: string) => (url === URL2 ? g2 : f.gateway).open(url, p) } }
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    f.enrolled('t2', 'u-bo2', '6a9e2f14-3b7c-4d18-a5e0-0000000000b2', URL2)
    const L2: Line = { ...LINE, phone_system_id: 'ps2', user: 'u-bo2', extension: '301', name: 'Bo Elsewhere', device_url: URL2 }
    renderApp(<App calling={deps} />, { route: '/org/t2/calls', me: meWith(USER, { ...USER, id: 't2', name: 'Birch Co' }), bare: true, routes: {
      'GET /tenants/t1/me/lines': { lines: [LINE], gateway: true }, 'GET /tenants/t2/me/lines': { lines: [L2], gateway: true },
      'GET /tenants/t1/me/directory': DIRECTORY, 'GET /tenants/t2/me/directory': { people: [] },
    } })
    await waitFor(() => expect(g2.connected && f.gateway.connected).toBe(true), { timeout: 8000 })
    const dial = await screen.findByRole('form', { name: 'Dial' })
    await userEvent.type(within(dial).getByLabelText('Number to call'), '100') // Birch Co's 100, on Birch Co's line
    await userEvent.click(within(dial).getByRole('button', { name: 'Call' }))
    await call('100')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Customer' }), 't1')
    await userEvent.click(await within(screen.getAllByRole('navigation')[0]).findByRole('link', { name: /Calls/ }))
    const card = await call('100') // not Cedar Works' Ada Front
    // Its transfer goes by number: this page holds Cedar Works' people, not Birch Co's.
    await userEvent.click(await within(card).findByRole('button', { name: 'Transfer' }))
    const dialog = await screen.findByRole('dialog', { name: 'Transfer 100' })
    expect(within(dialog).queryAllByRole('listitem')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    await userEvent.click(within(card).getByRole('button', { name: 'Hang up' }))
    const recent = screen.getByRole('region', { name: 'Recent calls' })
    await userEvent.click(await within(recent).findByRole('button', { name: 'Call 100 back' }))
    await waitFor(() => expect(g2.received.filter((m) => m.type === 'call')).toHaveLength(2))
    expect(f.gateway.received.some((m) => m.type === 'call')).toBe(false)
  })

  it('this browser cannot be signed out while any call is up on it', async () => {
    const { f } = app('/org/t1/my-phone', { routes: { 'GET /me/devices': { devices: [dev({})] } } })
    await available()
    f.gateway.ring()
    await userEvent.click(within(await screen.findByRole('alert')).getByRole('button', { name: 'Answer' }))
    const table = await screen.findByRole('table')
    await waitFor(() => expect(within(table).getByRole('button', { name: 'Sign out' })).toBeDisabled())
    expect(within(table).getByRole('button', { name: 'Sign out' })).toHaveAttribute('title', 'You can sign out after the call ends.')
  })

  it('a sign-in that ends during a 911 call keeps the call and its controls; PhotonID waits until it ends (D15)', async () => {
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    gateways.push(f.gateway)
    const source = new FakeSource()
    source.supportsPaste = false // production: signed out means straight to PhotonID
    renderApp(<App calling={f.deps} />, { route: '/org/t1/calls', me: meWith(USER), bare: true, source, routes: {
      'GET /tenants/t1/me/lines': { lines: [LINE], gateway: true }, 'GET /tenants/t1/me/directory': DIRECTORY,
      'GET /me/devices': () => new Response('{}', { status: 401 }), // PhotonID refused the renewal: the session ended
    } })
    await available()
    await userEvent.type(within(screen.getByRole('form', { name: 'Dial' })).getByLabelText('Number to call'), '911')
    await userEvent.click(screen.getByRole('button', { name: 'Call 911' }))
    await call('911')
    await userEvent.click(screen.getByRole('link', { name: 'My phone' }))
    expect(await screen.findByRole('heading', { name: 'Emergency call in progress' })).toBeInTheDocument()
    expect(screen.getByText(/your 911 call stays connected/)).toBeInTheDocument()
    await new Promise((r) => setTimeout(r, 50))
    expect(source.fake.signIn).not.toHaveBeenCalled()
    expect(f.gateway.connected).toBe(true)
    expect(f.media.made[0].closed).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Hang up' }))
    await waitFor(() => expect(source.fake.signIn).toHaveBeenCalledTimes(1))
    expect(f.gateway.received.filter((m) => m.type === 'bye')).toHaveLength(1)
    expect(f.media.made[0].closed).toBe(true)
    await waitFor(() => expect(f.gateway.connected).toBe(false))
  })

  it('the same holds an ordinary call; ringing alone holds nothing', async () => {
    const { f } = app('/org/t1/calls', { routes: { 'GET /me/devices': () => new Response('{}', { status: 401 }) } })
    await available()
    f.gateway.ring()
    await userEvent.click(within(await call()).getByRole('button', { name: 'Answer' }))
    await userEvent.click(screen.getByRole('link', { name: 'My phone' }))
    expect(await screen.findByRole('heading', { name: 'You’re on a call' })).toBeInTheDocument()
    expect(screen.getByText(/Your call stays connected/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Hang up' }))
    expect(await screen.findByRole('heading', { name: 'Developer sign-in' })).toBeInTheDocument()
    await waitFor(() => expect(f.gateway.connected).toBe(false))
  })

  it('Sign out waits for a 911 call; with an ordinary call it hangs up first', async () => {
    const { f, source } = app('/org/t1/calls')
    await available()
    const signOut = async () => {
      await userEvent.click(screen.getByRole('button', { name: /Ada Owner/ }))
      await userEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
    }
    await userEvent.type(within(screen.getByRole('form', { name: 'Dial' })).getByLabelText('Number to call'), '911')
    await userEvent.click(screen.getByRole('button', { name: 'Call 911' }))
    const emergency = await call('911')
    await signOut()
    expect(await screen.findByText('You can sign out after the 911 call ends. Stay on the line.')).toBeInTheDocument()
    expect(source.signOut).not.toHaveBeenCalled()
    await userEvent.click(within(emergency).getByRole('button', { name: 'Hang up' }))
    await waitFor(() => expect(screen.queryByText(/You can sign out after the 911 call/)).toBeNull())
    f.gateway.ring()
    await userEvent.click(within(await call()).getByRole('button', { name: 'Answer' }))
    await waitFor(() => expect(f.media.made).toHaveLength(2))
    await signOut()
    await waitFor(() => expect(source.signOut).toHaveBeenCalledTimes(1))
    expect(f.gateway.received.filter((m) => m.type === 'bye')).toHaveLength(2)
  })
})

// ---- after P2 and P3 merged (main c80499f): the gateway moving, the ring words, a full line, admins' own lines ----

describe('the softphone against P2 and P3 as built', () => {
  const OLD_URL = 'wss://gw-old.example.com:8443/v1/device'

  it('a browser set up before set-gateway moved the line’s gateway is told to set up again (not "not in this build"), and is', async () => {
    const f = fakeCalling() // only the new address (FAKE_URL's origin) is in this build
    f.enrolled('t1', 'u-bo', 'old-device', OLD_URL)
    const { calls } = app('/org/t1/my-phone', { f, routes: {
      'GET /me/devices': { devices: [dev({ id: 'old-device' })] },
      'POST /tenants/t1/me/devices': ENROLLED(DEVICE_ID), 'DELETE /me/devices/old-device': API.SIGNED_OUT,
    } })
    expect(await screen.findByText('The phone system’s address for calls changed since this browser was set up. Set it up again to use calls here.')).toBeInTheDocument()
    expect(screen.getByText('Setup needed')).toBeInTheDocument()
    expect(screen.queryByText('Calling isn’t available in this build.')).toBeNull()
    expect(within(await screen.findByRole('table')).getByText('This browser')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Set up again' }))
    await available()
    expect(f.gateway.urls).toEqual([FAKE_URL])
    expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(['/me/devices/old-device'])
  })

  it('My phone says where calls ring only where that is a fact: the engine’s own setting when taken over, nothing for a line no longer published', async () => {
    app('/org/t1/my-phone', { enrolled: false, lines: [{ ...LINE, user: 'u-adopted', state: 'adopted', device_url: undefined }],
      routes: { 'GET /me/devices': { devices: [] } } })
    expect(await screen.findByText('Where calls ring: As set on the engine. Your admin sets this.')).toBeInTheDocument()
    cleanup()
    app('/org/t1/my-phone', { enrolled: false, lines: [{ ...API.LINE_NOT_PUBLISHED, user: 'u-old' }], routes: { 'GET /me/devices': { devices: [] } } })
    expect(await screen.findByText('A line no longer on the phone system')).toBeInTheDocument()
    expect(screen.queryByText(/Where calls ring/)).toBeNull()
  })

  it('a site-limited admin sees “Not at your sites” for a user elsewhere, and “Publish first” only for one not published at their sites', async () => {
    const scoped = meWith({ ...OWNER, role: 'admin', scope: { sites: ['s1'] } })
    const draft = { ...PS.draft, users: { ...PS.draft.users, 'u-cy': { name: 'Cy Annex', site: 's2', extension: '130' } } }
    users(scoped, { 'GET /tenants/t1/phone-system': { ...PS, draft } }) // the links list only s1's published users (routes/devices.py list_links)
    const table = await screen.findByRole('table')
    await within(table).findByText('PhotonVox app')
    const row = (name: string) => within(table).getByText(name, { selector: 'strong' }).closest('tr') as HTMLElement
    expect(within(row('Cy Annex')).getAllByText('Not at your sites')).toHaveLength(2)          // the app column, and where Edit and Remove would be
    expect(within(row('Cy Annex')).queryByRole('button', { name: /^(Edit|Remove) / })).toBeNull()
    expect(within(row('Cy Annex')).queryByText('Publish first')).toBeNull()
    expect(within(row('New Hire')).getByText('Publish first')).toBeInTheDocument()
  })

  it('an admin who links themselves has their line read again at once, without a reload (Calls is there all along)', async () => {
    let lines: Line[] = []
    const { calls } = users(meWith(OWNER), {
      'GET /tenants/t1/me/lines': () => ({ lines, gateway: true }),
      'PUT /tenants/t1/phone-system/users/u-ada/link': () => { lines = [{ ...LINE, user: 'u-ada', name: 'Ada Front', extension: '100' }]; return LINKED('u-ada', 'p1') },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Manage the PhotonVox app for Ada Front' }))
    const dialog = await screen.findByRole('dialog')
    expect(nav()).toContain('Calls')
    const before = calls.filter((c) => c.path === '/tenants/t1/me/lines').length
    await userEvent.click(within(dialog).getByRole('button', { name: 'Link Ada Owner' }))
    await waitFor(() => expect(calls.filter((c) => c.path === '/tenants/t1/me/lines').length).toBeGreaterThan(before))
  })

  it('a line that turns ready meanwhile (a publish, a gateway set) is read on the next page opened', async () => {
    let lines: Line[] = [{ ...LINE, state: 'no_credential', device_url: undefined }]
    const { calls } = users(meWith(OWNER), { 'GET /tenants/t1/me/lines': () => ({ lines, gateway: true }) })
    await screen.findByRole('table')
    await waitFor(() => expect(calls.some((c) => c.path === '/tenants/t1/me/lines')).toBe(true))
    expect(nav()).toContain('Calls')
    const before = calls.filter((c) => c.path === '/tenants/t1/me/lines').length
    lines = [LINE]
    await userEvent.click(screen.getByRole('link', { name: /Sites/ }))
    await waitFor(() => expect(calls.filter((c) => c.path === '/tenants/t1/me/lines').length).toBeGreaterThan(before))
  })

  it('an admin’s own devices stay reachable: My phone is in the account menu (not for partner staff, who hold no line here)', async () => {
    app('/org/t1/calls', { me: meWith(OWNER), routes: { 'GET /me/devices': { devices: [dev({})] } } })
    await screen.findByRole('link', { name: /Calls/ })
    expect(nav()).not.toContain('My phone')
    await userEvent.click(screen.getByRole('button', { name: /Ada Owner/ }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'My phone' }))
    expect(await screen.findByRole('heading', { name: 'My phone' })).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: 'Your devices' })).toBeInTheDocument()
    cleanup()
    app('/org/t1/calls', { me: meWith({ ...OWNER, source: 'partner' }) })
    await screen.findByRole('heading', { name: 'Calls' })
    await userEvent.click(screen.getByRole('button', { name: /Ada Owner/ }))
    expect(screen.queryByRole('menuitem', { name: 'My phone' })).toBeNull()
    expect(screen.getByRole('menuitem', { name: 'Manage organization' })).toBeInTheDocument()
  })
})

describe('People and presence (P11)', () => {
  const T = '2026-12-15T14:00:00.000Z'
  const PRESENCE = {
    states: [{ extension: '100', state: 'on_call' as const, since: T }, { extension: '201', state: 'available' as const, since: T }],
    get parked() { return [{ slot: '5901', since: new Date(Date.now() - 3 * 60_000).toISOString() }] },      // three minutes before the test, not before the file: a minute into it that was four
  }
  const people = () => screen.findByRole('region', { name: 'People' }, { timeout: 8000 })
  const row = (list: HTMLElement, name: string) => within(list).getByText(name).closest('li') as HTMLElement

  it('lists colleagues with their state in words, follows each change, and lists parked calls for pickup', async () => {
    const f = fakeCalling({ gateway: { presence: PRESENCE } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    await waitFor(() => expect(within(row(list, 'Ada Front')).getByText('On a call')).toBeInTheDocument())
    expect(within(row(list, 'Cy Annex')).getByText('Offline')).toBeInTheDocument() // never named: nothing registered
    expect(within(list).queryByText('Bo User')).toBeNull() // your own line
    f.gateway.presenceChange([{ extension: '100', state: 'available', since: T }, { extension: '200', state: 'ringing', since: T }])
    await waitFor(() => expect(within(row(list, 'Ada Front')).getByText('Available')).toBeInTheDocument())
    expect(within(row(list, 'Cy Annex')).getByText('Ringing')).toBeInTheDocument()
    const parked = screen.getByRole('region', { name: 'Parked calls' })
    expect(within(parked).getByText('Parked in 5901')).toBeInTheDocument()
    expect(within(parked).getByText('3 min ago')).toBeInTheDocument()
    await userEvent.click(within(parked).getByRole('button', { name: 'Pick up the call parked in 5901' }))
    await call('5901')
    expect(f.gateway.received.find((m) => m.type === 'pickup')?.body).toMatchObject({ slot: '5901' })
    // The lot empties: the card goes.
    f.gateway.presenceChange([], [])
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Parked calls' })).toBeNull())
  })

  it('a click calls a colleague; while a call is up, it opens the transfer with them picked', async () => {
    const f = fakeCalling({ gateway: { presence: PRESENCE } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    await available()
    await userEvent.click(within(list).getByRole('button', { name: 'Call Cy Annex' }))
    const card = await call('Cy Annex')
    expect(f.gateway.received.find((m) => m.type === 'call')?.body).toMatchObject({ to: '200' })
    await waitFor(() => expect(within(card).getByRole('status')).toHaveTextContent(/^0:0\d/))
    await userEvent.click(within(list).getByRole('button', { name: 'Transfer to Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Transfer Cy Annex' })
    expect(within(dialog).getByRole('button', { name: /Ada Front/ })).toHaveAttribute('aria-pressed', 'true')
    expect(within(within(dialog).getByRole('button', { name: /Ada Front/ })).getByText('On a call')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Transfer now' }))
    expect(await within(screen.getByRole('region', { name: 'Recent calls' })).findByText(/Transferred\./)).toBeInTheDocument()
    expect(f.gateway.received.find((m) => m.type === 'transfer')?.body).toMatchObject({ to: '100' })
    // No call up any more: Call again.
    expect(within(list).getByRole('button', { name: 'Call Ada Front' })).toBeInTheDocument()
  })

  it('watches only while Calls is open: leaving the page stops the watch', async () => {
    const f = fakeCalling({ gateway: { presence: PRESENCE } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    await people()
    await waitFor(() => expect(f.gateway.watching).toBe(true))
    await userEvent.click(screen.getByRole('link', { name: /My phone/ }))
    await screen.findByRole('heading', { name: 'My phone' })
    await waitFor(() => expect(f.gateway.watching).toBe(false))
    expect(f.gateway.received.some((m) => m.type === 'presence_unwatch')).toBe(true)
  })

  it('when the gateway cannot say who is available, the list says so and still calls', async () => {
    const f = fakeCalling()
    f.gateway.presenceDown = true
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    expect(await within(list).findByText('Who’s available can’t be shown right now. You can still call and transfer.')).toBeInTheDocument()
    expect(within(list).queryByText('Offline')).toBeNull()
    await available()
    await userEvent.click(within(list).getByRole('button', { name: 'Call Ada Front' }))
    await call('Ada Front')
  })

  it('when the gateway says its states are stale, the list shows them as last known, without parked calls, until they are current', async () => {
    const f = fakeCalling({ gateway: { presence: PRESENCE } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    await waitFor(() => expect(within(row(list, 'Ada Front')).getByText('On a call')).toBeInTheDocument())
    expect(f.gateway.received.find((m) => m.type === 'presence_watch')?.body).toEqual({ stale: true, parties: true })
    expect(within(row(list, 'Ada Front')).getByText('On a call').closest('.ph-badge')).toHaveClass('ph-badge-warning')
    f.gateway.presenceStale(true)
    expect(await within(list).findByText(PRESENCE_STALE)).toBeInTheDocument()
    const badge = within(row(list, 'Ada Front')).getByText('On a call').closest('.ph-badge') as HTMLElement
    expect(badge).toHaveClass('pv-presence-stale')
    expect(badge).not.toHaveClass('ph-badge-warning')
    expect(badge).toHaveTextContent('On a call, last known')
    expect(screen.queryByRole('region', { name: 'Parked calls' })).toBeNull() // a stale slot is not offered for pickup
    // The transfer picker shows them as last known too.
    await available()
    await userEvent.click(within(list).getByRole('button', { name: 'Call Cy Annex' }))
    const card = await call('Cy Annex')
    await waitFor(() => expect(within(card).getByRole('status')).toHaveTextContent(/^0:0\d/))
    await userEvent.click(within(list).getByRole('button', { name: 'Transfer to Ada Front' }))
    const dialog = await screen.findByRole('dialog', { name: 'Transfer Cy Annex' })
    expect(within(within(dialog).getByRole('button', { name: /Ada Front/ })).getByText('On a call').closest('.ph-badge')).toHaveClass('pv-presence-stale')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    // Current again, with what changed meanwhile.
    f.gateway.presenceStale(false, [{ extension: '100', state: 'available', since: T }])
    await waitFor(() => expect(within(row(list, 'Ada Front')).getByText('Available').closest('.ph-badge')).toHaveClass('ph-badge-ok'))
    expect(within(list).queryByText(PRESENCE_STALE)).toBeNull()
    expect(screen.getByRole('region', { name: 'Parked calls' })).toBeInTheDocument()
  })

  it('a gateway without presence_stale is watched as before: no stale asked, the states shown as current', async () => {
    const f = fakeCalling({ gateway: { presence: PRESENCE, features: ['hold', 'dtmf', 'transfer', 'park', 'presence'] } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    await waitFor(() => expect(within(row(list, 'Ada Front')).getByText('On a call')).toBeInTheDocument())
    expect(f.gateway.received.find((m) => m.type === 'presence_watch')?.body).toEqual({})
    f.gateway.presenceStale(true, [{ extension: '100', state: 'available', since: T }])
    await waitFor(() => expect(within(row(list, 'Ada Front')).getByText('Available')).toBeInTheDocument())
    expect(within(list).queryByText(PRESENCE_STALE)).toBeNull()
  })

  it('a gateway without presence: the list without states, and nothing asked', async () => {
    const f = fakeCalling({ gateway: { features: ['hold', 'dtmf', 'transfer', 'park'] } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    await available()
    expect(within(list).queryByText('Offline')).toBeNull()
    expect(within(list).queryByText(/Who’s available/)).toBeNull()
    expect(f.gateway.received.some((m) => m.type === 'presence_watch')).toBe(false)
  })

  it('with as many calls as the line allows, Call and Pick up say so', async () => {
    const f = fakeCalling({ gateway: { presence: PRESENCE, answers: false } })
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f })
    const list = await people()
    await available()
    for (const n of ['301', '302', '303']) {
      await userEvent.click(within(list).getByRole('button', { name: 'Call Ada Front' }))
      await waitFor(() => expect(f.gateway.received.filter((m) => m.type === 'call')).toHaveLength(Number(n) - 300))
    }
    await userEvent.click(within(list).getByRole('button', { name: 'Call Cy Annex' }))
    expect(await within(list).findByRole('alert')).toHaveTextContent('You’re on as many calls as your line allows. End one first.')
    const parked = screen.getByRole('region', { name: 'Parked calls' })
    await userEvent.click(within(parked).getByRole('button', { name: 'Pick up the call parked in 5901' }))
    expect(await within(parked).findByRole('alert')).toHaveTextContent('You’re on as many calls as your line allows. End one first.')
  })

  it('a long list can be searched', async () => {
    const many = { people: Array.from({ length: 14 }, (_, i) => ({ user: `u-${i}`, name: `Person ${String.fromCharCode(65 + i)}`, extension: String(300 + i), site_name: '' })) }
    const f = fakeCalling()
    f.enrolled('t1', 'u-bo', DEVICE_ID)
    app('/org/t1/calls', { f, routes: { 'GET /tenants/t1/me/directory': many } })
    const list = await people()
    await userEvent.type(within(list).getByLabelText('Find a person'), 'person c')
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    await userEvent.clear(within(list).getByLabelText('Find a person'))
    await userEvent.type(within(list).getByLabelText('Find a person'), '31')
    expect(within(list).getAllByRole('listitem')).toHaveLength(4) // 310 to 313
    await userEvent.type(within(list).getByLabelText('Find a person'), '9')
    expect(within(list).getByText('No one matches.')).toBeInTheDocument()
  })
})


// ---- a person with only their own phone: the softphone area and nothing else ----

describe('a user with only their own phone sees the softphone area and nothing else', () => {
  const NOT_FOR_YOU = 'Your role doesn’t include this page.'
  const ADMIN_API = /console-tokens|entry-tokens|alert-settings|\/alerts|\/members|\/sites|\/phones|\/users|\/dashboard|\/problems|\/numbers|\/phone-system|\/audit/u

  const ONLY_VOX = { home: 'https://account.photonind.com/', organization: { id: 't1', slug: 'cedar-works', name: 'Cedar Works' },
    apps: [{ key: 'vox', name: 'PhotonVox', state: 'open', url: 'https://vox.photonind.com/org/cedar-works/' }] }
  const WITH_GUARD = { ...ONLY_VOX, apps: [...ONLY_VOX.apps, { key: 'guard', name: 'PhotonGuard', state: 'open', url: 'https://guard.photonind.com/org/cedar-works/' }] }

  it('has Calls and My phone in the sidebar, no app switcher, and only Sign out in the account menu', async () => {
    app('/org/t1/calls', { routes: { 'GET /v1/me/apps': ONLY_VOX } })
    await screen.findByRole('link', { name: /Calls/ })
    expect(nav()).toEqual(['Calls', 'My phone'])
    expect(screen.queryByRole('button', { name: 'Switch app' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Ada Owner/ }))
    expect(within(screen.getByRole('menu', { name: 'Account' })).getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Sign out'])
  })

  it('keeps the app switcher when another product is open to them (their role there is their own)', async () => {
    app('/org/t1/calls', { routes: { 'GET /v1/me/apps': WITH_GUARD } })
    expect(await screen.findByRole('button', { name: 'Switch app' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Ada Owner/ }))
    expect(within(screen.getByRole('menu', { name: 'Account' })).getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Sign out'])
  })

  it('an admin keeps the app switcher and Manage organization', async () => {
    app('/org/t1/calls', { me: meWith(OWNER) })
    await screen.findByRole('link', { name: /Calls/ })
    expect(screen.getByRole('button', { name: 'Switch app' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Ada Owner/ }))
    expect(within(screen.getByRole('menu', { name: 'Account' })).getByRole('menuitem', { name: 'Manage organization' })).toBeInTheDocument()
  })

  it.each([
    'settings', 'settings/team', 'settings/templates', 'settings/alerts', 'settings/console', 'settings/entry', 'settings/audit',
    'users', 'phones', 'numbers', 'call-flows', 'sites', 'phone-system', 'site/main',
  ])('a direct address, /%s, says the page is not for them and asks the API for nothing of the organization', async (page) => {
    const { calls } = app(`/org/t1/${page}`)
    expect(await screen.findByText(NOT_FOR_YOU)).toBeInTheDocument()
    await new Promise((r) => setTimeout(r, 30))
    expect(calls.filter((c) => ADMIN_API.test(c.path))).toEqual([])
  })

  it('opened cold, the home page waits for the lines and then starts at Calls, never flashing My phone', async () => {
    const seen: string[] = []
    const obs = new MutationObserver(() => { const h = document.querySelector('h1,h2')?.textContent; if (h && seen[seen.length - 1] !== h) seen.push(h) })
    obs.observe(document.body, { childList: true, subtree: true })
    app('/org/t1/', { routes: { 'GET /tenants/t1/me/lines': () => new Promise((r) => setTimeout(() => r({ lines: [LINE], gateway: true }), 60)) } })
    expect(await screen.findByRole('heading', { name: 'Calls' })).toBeInTheDocument()
    obs.disconnect()
    expect(seen).not.toContain('My phone')
  })

  it('a first read that fails starts at Calls, which says so and offers to try again', async () => {
    app('/org/t1/', { routes: { 'GET /tenants/t1/me/lines': () => { throw new Error('boom') } } })
    await waitFor(() => expect(screen.getByText('We couldn’t check your phone line right now.')).toBeInTheDocument())       // (it reads again on arriving: the text may be replaced once)
    expect(screen.getByRole('heading', { name: 'Calls' })).toBeInTheDocument()
  })

  it('with several organizations and none remembered, the first one opens, not a Customers list', async () => {
    const t2 = { ...USER, id: 't2', name: 'Birch Co', slug: 'birch-co' }
    app('/', { me: meWith(USER, t2), routes: { 'GET /tenants/t2/me/lines': { lines: [], gateway: true } } })
    expect(await screen.findByRole('heading', { name: 'Calls' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Customers' })).toBeNull()
  })

  it('starts at Calls where the app is offered, and at My phone where it is not', async () => {
    app('/org/t1/')
    expect(await screen.findByRole('heading', { name: 'Calls' })).toBeInTheDocument()
    cleanup()
    app('/org/t1/', { routes: { 'GET /tenants/t1/me/lines': { lines: [], gateway: false } } })
    expect(await screen.findByRole('heading', { name: 'My phone' })).toBeInTheDocument()
  })

  it('in several organizations, none of which they run: the organization switcher, no Customers list', async () => {
    const t2 = { ...USER, id: 't2', name: 'Birch Co', slug: 'birch-co' }
    app('/org/t1/calls', { me: meWith(USER, t2), routes: { 'GET /tenants/t2/me/lines': { lines: [], gateway: true } } })
    await screen.findByRole('link', { name: /Calls/ })
    expect(nav()).toEqual(['Calls', 'My phone'])
    expect(screen.getByLabelText('Customer')).toBeInTheDocument()
  })
})
