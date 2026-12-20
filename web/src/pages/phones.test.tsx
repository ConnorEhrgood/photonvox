import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { PhoneCard, PhonesSetup } from '../api/types'
import { meWith, OWNER, renderApp, USER } from '../test/helpers'
import { AddPhonesPage, DEFAULT_SCAN, LOCKED_WORDS, nextHint, PhoneProgress, PhonesPage, removeSentence, type ScanDeps } from './Phones'

const B = '/tenants/t1'
const online = { status: 'online', account_status: 'normal', firmware: '' }
const card = (o: Partial<PhoneCard> = {}): PhoneCard => ({
  id: 'p1', mac: '00:0B:82:ED:16:CF', serial: '20EYZK0JA0ED16CF', model: 'GRP2602G', site_id: 's1', user: { key: 'u-ada', name: 'Ada Front', extension: '100' },
  state: 'ready', steps: { added: true, online: false, registered: false }, gdms: { status: 'offline', account_status: 'none', firmware: '' },
  error_code: '', error: '', created_at: '2026-12-12T10:00:00Z', warnings: [], enrollment: { state: 'done', steps: [], waiting_for_publish: false, retrying: false }, ...o })
const SETUP = (o: Partial<PhonesSetup> = {}): PhonesSetup => ({
  sites: [{ id: 's1', slug: 'main', name: 'Main office', ready: true, code: '', reason: '' },
    { id: 's2', slug: 'annex', name: 'Annex', ready: false, code: 'no_emergency_address', reason: 'This site has no validated emergency (911) address yet.' }],
  site: 's1', users: [{ key: 'u-ada', name: 'Ada Front', extension: '100', has_phone: false }, { key: 'u-ben', name: 'Ben Office', extension: '101', has_phone: true }],
  next_extension: '102', address: '1 Mill Road, Asheville, NC 28801', taken_over: false, ...o })
const confirmAddress = () => userEvent.click(screen.getByRole('checkbox', { name: /I confirm this phone will be at 1 Mill Road, Asheville, NC 28801/ }))
const refuse = (status: number, detail: string) => new Response(JSON.stringify({ detail: { code: 'x', detail } }), { status })
/** The extensions above Step 4's list (STEP5-PLAN WP8; pages/phonelevel.test.tsx tests them): before the phone system runs. */
const NO_EXTENSIONS = { [`GET ${B}/phones/ext`]: { published: false, site: null, sites: [] }, [`GET ${B}/phones/removed`]: [] }

function fakeScan(texts: string[][], over: Partial<ScanDeps> = {}) {
  const stop = vi.fn()
  let i = 0
  const scan: ScanDeps = {
    detector: async () => ({ kind: 'zxing', detect: async () => texts[Math.min(i++, texts.length - 1)] }),
    camera: async () => ({ stream: {} as MediaStream, stop }), beep: vi.fn(), everyMs: 5, ...over }
  return { scan, stop }
}

describe('the phones list', () => {
  it('shows each phone with its progress in words, and removes or retries', async () => {
    let phones = [card(), card({ id: 'p2', mac: '00:0B:82:A1:B2:C3', user: null, state: 'failed', error: 'The serial number does not match this MAC.' }),
      card({ id: 'p4', mac: '00:0B:82:00:00:04', adopted: true, user: { key: 'u-pat', name: 'Pat Pastor', extension: '102' } }),
      card({ id: 'p3', model: '', user: { key: 'u-cy', name: 'Cy New', extension: '102' }, state: 'enrolling', enrollment: { state: 'queued', steps: [], waiting_for_publish: true, retrying: false } })]
    const routes = {
      ...NO_EXTENSIONS, [`GET ${B}/phones`]: () => phones, [`GET ${B}/sites`]: [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'UTC' }],
      [`DELETE ${B}/phones/p1`]: () => { phones = phones.filter((p) => p.id !== 'p1'); return card({ state: 'removing' }) },
      [`POST ${B}/phones/p2/retry`]: () => { phones = phones.map((p) => (p.id === 'p2' ? { ...p, state: 'ready' as const, error: '' } : p)); return phones[1] },
    }
    vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes })
    expect(await screen.findByText('Ada Front (100)')).toBeInTheDocument()
    expect(screen.getByText('The serial number does not match this MAC.')).toBeInTheDocument()
    expect(screen.getByText('Adding the user first…')).toBeInTheDocument()
    expect(screen.getAllByText('Main office')).toHaveLength(4)
    expect(screen.getByText('Not taken over yet')).toBeInTheDocument()
    expect(screen.getByText('This phone was set up before PhotonVox took over. Photon needs to take it over once before it can be changed here. Ask Photon.')).toBeInTheDocument()
    expect(screen.queryByText('Adopted')).toBeNull()
    expect(screen.queryByText('Changed only by Photon')).toBeNull()
    expect(screen.getAllByRole('button', { name: 'Remove' })).toHaveLength(2)          // not the adopted phone
    expect(screen.getByRole('link', { name: 'Add phones' })).toHaveAttribute('href', '/add')
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0])        // cancelled
    expect(screen.getByText('Ada Front (100)')).toBeInTheDocument()
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0])
    await waitFor(() => expect(screen.queryByText('Ada Front (100)')).toBeNull())
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.queryByText('The serial number does not match this MAC.')).toBeNull())
  })

  it('shows an adopted phone with its reason, a converted phone as any other, and the safety line as Photon staff’s, converted or not', async () => {
    const phones = [
      card({ id: 'a1', mac: '00:0B:82:00:01:01', adopted: true, locked: 'adopted', user: { key: 'u-pat', name: 'Pat Pastor', extension: '101' } }),
      card({ id: 'c1', mac: '00:0B:82:00:01:00', adopted: false, converted: true, locked: '', gdms: online,
        removal: { reset: true, password: 'rotate', others: 0, account: 'delete' }, user: { key: 'u-main', name: 'Main Office', extension: '100' } }),
      card({ id: 's1', mac: '00:0B:82:00:07:01', model: 'HT801', adopted: true, locked: 'safety', user: { key: 'u-lift', name: 'Elevator', extension: '701' } }),
      card({ id: 's2', mac: '00:0B:82:00:07:02', model: 'HT801', adopted: false, converted: true, locked: 'safety', user: { key: 'u-lift2', name: 'Elevator', extension: '702' } })]
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: { ...NO_EXTENSIONS, [`GET ${B}/phones`]: phones, [`GET ${B}/sites`]: [] } })
    const rows = await screen.findAllByRole('row')
    const row = (mac: string) => rows.find((r) => r.textContent?.includes(mac))!
    const adopted = row('00:0B:82:00:01:01')
    expect(within(adopted).getByText('Not taken over yet')).toBeInTheDocument()
    expect(within(adopted).getByText(LOCKED_WORDS.adopted)).toBeInTheDocument()
    expect(within(adopted).queryByRole('button')).toBeNull()
    const converted = row('00:0B:82:00:01:00')
    expect(within(converted).queryByText('Not taken over yet')).toBeNull()
    expect(within(converted).queryByText(/Photon needs to take it over|Changed only by/)).toBeNull()
    expect(within(converted).getByRole('button', { name: 'Remove' })).toBeEnabled()
    for (const mac of ['00:0B:82:00:07:01', '00:0B:82:00:07:02']) {                  // the elevator's adapter, adopted or converted: the same plain words, no button
      const lift = row(mac)
      expect(within(lift).getByText('Photon staff only')).toBeInTheDocument()
      expect(within(lift).getByText('This phone is an analog adapter or carries a safety line (such as the elevator’s emergency line), so it is changed only by Photon staff. Ask Photon.')).toBeInTheDocument()
      expect(within(lift).queryByRole('button')).toBeNull()
      expect(within(lift).queryByText('Not taken over yet')).toBeNull()
    }
    expect(screen.getAllByRole('button', { name: 'Remove' })).toHaveLength(1)
  })

  it('falls back on adopted for an API that does not say why (no `locked`)', async () => {
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: { ...NO_EXTENSIONS, [`GET ${B}/phones`]: [card({ adopted: true })], [`GET ${B}/sites`]: [] } })
    expect(await screen.findByText(LOCKED_WORDS.adopted)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
  })

  it('says when there are none, and offers adding only to those who may; a user is told the page isn’t theirs', async () => {
    const viewer = { ...OWNER, role: 'admin' as const, capabilities: ['vox.phone_system.view'] }
    const { unmount } = renderApp(<PhonesPage />, { me: meWith(viewer), routes: { ...NO_EXTENSIONS, [`GET ${B}/phones`]: [], [`GET ${B}/sites`]: [] } })
    expect(await screen.findByText('No phones added yet.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Add phones' })).toBeNull()
    unmount()
    renderApp(<PhonesPage />, { me: meWith(USER), routes: {} })
    expect(await screen.findByText('Your role doesn’t include this page.')).toBeInTheDocument()
  })

  it('shows a failed action plainly', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(<PhonesPage />, { me: meWith(OWNER), routes: { ...NO_EXTENSIONS, [`GET ${B}/phones`]: [card()], [`GET ${B}/sites`]: [],
      [`DELETE ${B}/phones/p1`]: () => refuse(409, 'This phone is still being added or removed.') } })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('This phone is still being added or removed.')).toBeInTheDocument()
  })
})

describe('removing a phone and its user', () => {
  const VISITOR = { key: 'u-visiting-speaker', name: 'Visiting Speaker', extension: '103' }
  const added = (o: Partial<PhoneCard> = {}) => card({ id: 'pv', user: VISITOR, created_user: true, user_removable: { ok: true, reason: '' }, ...o })

  it('offers the phone alone and, for a user the phone was added with, the phone and the user; each asks first and says what goes', async () => {
    let phones = [added()]
    const routes = {
      ...NO_EXTENSIONS, [`GET ${B}/phones`]: () => phones, [`GET ${B}/sites`]: [],
      [`DELETE ${B}/phones/pv?with_user=true`]: () => { phones = []; return null },
    }
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    const { calls } = renderApp(<PhonesPage />, { me: meWith(OWNER), routes })
    expect(await screen.findByText('Visiting Speaker (103)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove phone and user' }))          // cancelled
    expect(confirm.mock.calls[0][0]).toContain('and its user Visiting Speaker (extension 103)')
    expect(confirm.mock.calls[0][0]).toContain('the extension number can be used again')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Remove phone and user' }))
    await waitFor(() => expect(screen.queryByText('Visiting Speaker (103)')).toBeNull())
    expect(calls.find((c) => c.method === 'DELETE')!.path).toBe(`${B}/phones/pv?with_user=true`)
  })

  it('removes the phone alone with the plain button, and shows no second button for a user it may not take', async () => {
    const phones = [added({ user_removable: { ok: false, reason: 'Another phone uses this user’s extension.' } }), added({ id: 'p2', created_user: false, user_removable: { ok: false, reason: '' } })]
    const routes = { ...NO_EXTENSIONS, [`GET ${B}/phones`]: phones, [`GET ${B}/sites`]: [], [`DELETE ${B}/phones/pv`]: null }
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const { calls } = renderApp(<PhonesPage />, { me: meWith(OWNER), routes })
    await screen.findAllByText('Visiting Speaker (103)')
    expect(screen.queryByRole('button', { name: 'Remove phone and user' })).toBeNull()
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0])
    await waitFor(() => expect(calls.find((c) => c.method === 'DELETE')?.path).toBe(`${B}/phones/pv`))
  })

  it('shows a removal that stopped, with what to do, and the card’s reason a user stays', async () => {
    const stopped = added({ error: 'Removal stopped: GDMS refused the change (Photon has been told). Remove it again to finish.',
      enrollment: { state: 'failed', kind: 'remove', steps: ['device_deleted', 'user_unpublished'], waiting_for_publish: false, retrying: false, removal_stopped: true } })
    renderApp(<AddPhonesPage pollMs={20} />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP(),
      [`POST ${B}/phones`]: () => stopped, [`GET ${B}/phones/pv`]: () => stopped } })
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    await userEvent.type(screen.getByRole('textbox', { name: /MAC and serial/ }), '000B82ED16CF 20EYZK0JA0ED16CF')
    await userEvent.click(screen.getByRole('radio', { name: 'No user yet' }))
    await confirmAddress()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText(/Removal stopped: GDMS refused the change/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument()                    // Remove again finishes it
  })
})

describe('progress and hints', () => {
  it('says each state in words', () => {
    const { rerender } = renderApp(<PhoneProgress card={card({ state: 'removed' })} />, { routes: {}, bare: true })
    expect(screen.getByText('Removed')).toBeInTheDocument()
    rerender(<PhoneProgress card={card({ state: 'removing' })} />)
    expect(screen.getByText('Removing…')).toBeInTheDocument()
    rerender(<PhoneProgress card={card({ state: 'enrolling', enrollment: { state: 'queued', steps: [], waiting_for_publish: false, retrying: true } })} />)
    expect(screen.getByText('Retrying…')).toBeInTheDocument()
    rerender(<PhoneProgress card={card({ state: 'enrolling', enrollment: undefined })} />)
    expect(screen.getByText('Adding…')).toBeInTheDocument()
    rerender(<PhoneProgress card={card({ steps: { added: true, online: true, registered: true } })} />)
    expect(screen.getByText('✓ Registered')).toBeInTheDocument()
  })

  it('says that a phone is being reset while GDMS finishes it, for how long at most, how long so far, and that its password is already changed once that is true', () => {
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date('2026-12-20T10:02:05Z'))
      const progress = { stage: 'resetting' as const, requested_at: '2026-12-20T10:00:00+00:00', up_to_s: 300, password_changed: false, task_status: 2, phone_online: true }
      const removing = (p: typeof progress | null) => card({ state: 'removing', enrollment: { state: 'queued', kind: 'remove', steps: ['reset_requested'], waiting_for_publish: false, retrying: false, progress: p } })
      const { rerender } = renderApp(<PhoneProgress card={removing(progress)} />, { routes: {}, bare: true })
      expect(screen.getByText('Removing: resetting the phone, up to 5 minutes')).toBeInTheDocument()
      expect(screen.getByText(/2:05 so far\./)).toBeInTheDocument()
      expect(screen.queryByText(/Its password is already changed/)).toBeNull()               // not said until it is true
      act(() => { vi.advanceTimersByTime(3000) })
      expect(screen.getByText(/2:08 so far\./)).toBeInTheDocument()                          // the page counts the seconds itself
      rerender(<PhoneProgress card={removing({ ...progress, password_changed: true })} />)
      expect(screen.getByText(/Its password is already changed\./)).toBeInTheDocument()
      rerender(<PhoneProgress card={removing({ ...progress, up_to_s: 60, requested_at: null })} />)
      expect(screen.getByText('Removing: resetting the phone, up to 1 minute')).toBeInTheDocument()
      expect(screen.queryByText(/so far/)).toBeNull()                                         // no time recorded: no elapsed time made up
      rerender(<PhoneProgress card={removing({ ...progress, requested_at: 'not a time' })} />)
      expect(screen.queryByText(/so far/)).toBeNull()
      rerender(<PhoneProgress card={removing({ ...progress, requested_at: '2026-12-20T10:10:00+00:00' })} />)
      expect(screen.getByText(/0:00 so far\./)).toBeInTheDocument()                          // this page's clock a little behind the server's: never below zero
      rerender(<PhoneProgress card={removing(null)} />)
      expect(screen.getByText('Removing…')).toBeInTheDocument()                               // not waiting for a reset (the user's publish, a retry): the plain word
    } finally { vi.useRealTimers() }
  })

  it('tells the integrator what comes next', () => {
    expect(nextHint(card({ state: 'failed' }))).toBe('')
    expect(nextHint(card())).toMatch(/Plug the phone in/)
    expect(nextHint(card({ steps: { added: true, online: true, registered: false } }))).toMatch(/Waiting for it to sign in/)
    expect(nextHint(card({ user: null, steps: { added: true, online: true, registered: false } }))).toMatch(/no line until a user/)
    expect(nextHint(card({ steps: { added: true, online: true, registered: true } }))).toMatch(/Ready/)
  })

  it('has real defaults for the camera', () => {
    expect(DEFAULT_SCAN.everyMs).toBe(200)
    expect(typeof DEFAULT_SCAN.detector).toBe('function')
    DEFAULT_SCAN.beep()
    void DEFAULT_SCAN.camera().catch(() => {})
    void DEFAULT_SCAN.detector().catch(() => {})
  })
})

describe('adding phones', () => {
  it('arrives from the Users page with the site and the person chosen already, and adds the phone for them', async () => {
    const routes = { [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP(), [`POST ${B}/phones`]: () => card({ state: 'enrolling' }) }
    const { calls } = renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes, route: '/add?site=s1&user=u-ada' })
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    await userEvent.type(screen.getByRole('textbox', { name: /MAC and serial/ }), '000B82ED16CF 20EYZK0JA0ED16CF')
    expect(screen.getByRole('combobox', { name: 'User' })).toHaveValue('u-ada')
    await confirmAddress()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(calls.find((c) => c.method === 'POST')!.body).toMatchObject({ site_id: 's1', assign: { kind: 'user', user: 'u-ada' } })
    expect(calls.some((c) => c.path === `${B}/phones/setup?site_id=s1`)).toBe(true)
  })

  it('a person who is not on this site’s list is not added: the choice is asked for again', async () => {
    const routes = { [`GET ${B}/phones/setup?site_id=s1`]: SETUP(), [`GET ${B}/phones/setup`]: SETUP() }
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes, route: '/add?site=s1&user=u-nobody' })
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    await userEvent.type(screen.getByRole('textbox', { name: /MAC and serial/ }), '000B82ED16CF 20EYZK0JA0ED16CF')
    await confirmAddress()
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()
  })

  it('says the 911 rule before any scan, and offers nothing at a site without a validated address', async () => {
    localStorage.setItem('pv.phones.site.t1', 's2')
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup?site_id=s2`]: SETUP({ site: 's2', users: [] }) } })
    expect(await screen.findByRole('alert')).toHaveTextContent('no validated emergency (911) address')
    expect(screen.queryByRole('tab', { name: 'Scan' })).toBeNull()
    expect(screen.getByRole('option', { name: 'Annex (not ready)' })).toBeInTheDocument()
  })

  it('scans the MAC and serial in one pass, beeps, and adds the phone for a user; its card follows it', async () => {
    const { scan, stop } = fakeScan([['GRP2602G'], ['000B82ED16CF', '6947273701234'], ['20EYZK0JA0ED16CF']])
    let polled = 0
    const routes = {
      [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP(),
      [`POST ${B}/phones`]: () => card({ state: 'enrolling', enrollment: { state: 'queued', steps: [], waiting_for_publish: false, retrying: false } }),
      [`GET ${B}/phones/p1`]: () => { polled++; return card({ steps: { added: true, online: polled > 1, registered: polled > 2 } }) },
    }
    const { calls } = renderApp(<AddPhonesPage scan={scan} pollMs={20} />, { me: meWith(OWNER), routes })
    const warning = await screen.findByTestId('location-warning')
    expect(warning).toHaveTextContent('The phone must be at this site’s address.')
    expect(warning).toHaveTextContent('1 Mill Road, Asheville, NC 28801')
    expect(warning).toHaveTextContent('Limiting one phone’s calling is not available')
    await userEvent.click(screen.getByRole('button', { name: 'Start camera' }))
    expect(await screen.findByText(/GRP2602G · MAC 00:0B:82:ED:16:CF · SN 20EYZK0JA0ED16CF/)).toBeInTheDocument()
    await waitFor(() => expect(scan.beep).toHaveBeenCalled())
    expect(stop).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Scan another' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()                // nobody chosen yet
    await userEvent.type(screen.getByRole('textbox', { name: 'Search users' }), 'ben')
    expect(screen.queryByRole('option', { name: /Ada Front/ })).toBeNull()
    expect(screen.getByRole('option', { name: 'Ben Office (101) · has a phone' })).toBeInTheDocument()
    await userEvent.clear(screen.getByRole('textbox', { name: 'Search users' }))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'User' }), 'u-ada')
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()               // the address is not confirmed yet
    await confirmAddress()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(calls.find((c) => c.method === 'POST')!.body).toEqual({ site_id: 's1', mac: '000B82ED16CF', serial: '20EYZK0JA0ED16CF', assign: { kind: 'user', user: 'u-ada' },
      location_confirmed: true })
    expect(await screen.findByText('✓ Registered', {}, { timeout: 2000 })).toBeInTheDocument()
    expect(screen.getByText(/Ready: it can make and take calls/)).toBeInTheDocument()
    expect(screen.queryByTestId('found')).toBeNull()                                  // ready for the next box
  })

  it('stops the camera on request, and says why it could not start', async () => {
    const { scan, stop } = fakeScan([[]])
    renderApp(<AddPhonesPage scan={scan} />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP() } })
    await userEvent.click(await screen.findByRole('button', { name: 'Start camera' }))
    expect(await screen.findByText(/PhotonVox’s barcode reader/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(stop).toHaveBeenCalled()
    scan.camera = async () => { throw new Error('The camera was not allowed.') }
    await userEvent.click(screen.getByRole('button', { name: 'Start camera' }))
    expect(await screen.findByText('The camera was not allowed.')).toBeInTheDocument()
  })

  it('says which reader it uses when the browser has its own', async () => {
    const { scan } = fakeScan([[]], { detector: async () => ({ kind: 'native', detect: async () => [] }) })
    renderApp(<AddPhonesPage scan={scan} />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP() } })
    await userEvent.click(await screen.findByRole('button', { name: 'Start camera' }))
    expect(await screen.findByText(/the browser’s barcode reader/)).toBeInTheDocument()
  })

  it('takes typed or pasted phones one by one, for a new user or nobody, and shows the API’s refusal', async () => {
    let n = 0
    const routes = {
      [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP(),
      [`POST ${B}/phones`]: () => (++n === 1 ? refuse(409, 'This phone is already added. Remove it first to add it again.')
        : card({ id: `p${n}`, user: n === 2 ? { key: 'u-cy', name: 'Cy New', extension: '150' } : null, steps: { added: true, online: true, registered: false } })),
      [`GET ${B}/phones/p3`]: () => card({ id: 'p3', user: null, steps: { added: true, online: true, registered: false } }),
    }
    const { calls } = renderApp(<AddPhonesPage pollMs={20} />, { me: meWith(OWNER), routes })
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    const box = screen.getByRole('textbox', { name: /MAC and serial/ })
    await userEvent.type(box, 'nothing here')
    expect(screen.getByText(/No MAC or serial found/)).toBeInTheDocument()
    await userEvent.clear(box)
    await userEvent.click(box)
    await userEvent.paste('000B82ED16CF 20EYZK0JA0ED16CF\n001565A1B2C3 20EYZK0JA0A1B2C3')
    expect(screen.getByText('2 phones: add them one by one.')).toBeInTheDocument()
    expect(screen.queryByText(/not one of Grandstream’s/)).toBeNull()
    await userEvent.click(screen.getByRole('radio', { name: 'A new user' }))
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()
    await userEvent.type(screen.getByRole('textbox', { name: 'New user’s name' }), 'Cy New')
    await userEvent.type(screen.getByRole('textbox', { name: 'Extension' }), '1a50')
    await confirmAddress()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText('This phone is already added. Remove it first to add it again.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))      // (a refusal keeps the confirmation: the same phone, the same address)
    expect(await screen.findByText('Cy New (150)')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')[1].body).toMatchObject({ assign: { kind: 'new', name: 'Cy New', extension: '150' } })
    // The second pasted phone is next: a MAC that is not Grandstream's is warned about, and it goes on nobody yet.
    expect(await screen.findByText(/MAC 00:15:65:A1:B2:C3/)).toBeInTheDocument()
    expect(screen.getByText('This MAC is not one of Grandstream’s. Check it against the label.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'No user yet' }))
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()               // each phone is confirmed on its own
    await confirmAddress()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText(/no line until a user is chosen/)).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')[2].body).toMatchObject({ mac: '001565A1B2C3', assign: { kind: 'none' } })
    expect(screen.queryByTestId('found')).toBeNull()                                  // both pasted phones added
  })

  it('moves to another site and remembers it', async () => {
    const routes = { [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP(), [`GET ${B}/phones/setup?site_id=s2`]: SETUP({ site: 's2', users: [] }) }
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes })
    await userEvent.selectOptions(await screen.findByRole('combobox'), 's2')
    expect(await screen.findByRole('alert')).toHaveTextContent('911')
    expect(localStorage.getItem('pv.phones.site.t1')).toBe('s2')
  })

  it('says when there is no site to add phones at, and refuses people whose role does not include it', async () => {
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: SETUP({ sites: [], site: null }) } })
    expect(await screen.findByText('There is no site where you can add phones.')).toBeInTheDocument()
  })

  it('is not for users', async () => {
    renderApp(<AddPhonesPage />, { me: meWith(USER), routes: { [`GET ${B}/phones/setup`]: SETUP() } })
    expect(await screen.findByText('Your role does not include adding phones.')).toBeInTheDocument()
  })

  it('retries and removes from the card', async () => {
    let state: PhoneCard['state'] = 'failed'
    const routes = {
      [`GET ${B}/phones/setup`]: SETUP(), [`GET ${B}/phones/setup?site_id=s1`]: SETUP(),
      [`POST ${B}/phones`]: () => card({ state: 'failed', error: 'GDMS refused the change (Photon has been told).' }),
      [`POST ${B}/phones/p1/retry`]: () => { state = 'ready'; return card({ steps: { added: true, online: true, registered: true } }) },
      [`DELETE ${B}/phones/p1`]: () => { state = 'removed'; return null },
      [`GET ${B}/phones/p1`]: () => card({ state }),
    }
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(<AddPhonesPage pollMs={20} />, { me: meWith(OWNER), routes })
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    await userEvent.type(screen.getByRole('textbox', { name: /MAC and serial/ }), '000B82ED16CF 20EYZK0JA0ED16CF')
    await userEvent.click(screen.getByRole('radio', { name: 'No user yet' }))
    await confirmAddress()
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText('GDMS refused the change (Photon has been told).')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('✓ Registered')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await act(async () => { await new Promise((r) => setTimeout(r, 80)) })
    expect(await screen.findByText('Removed')).toBeInTheDocument()
  })
})

describe('the 911 address the person confirmed', () => {
  const TWO = [{ id: 's1', slug: 'main', name: 'Main office', ready: true, code: '', reason: '' }, { id: 's2', slug: 'annex', name: 'Annex', ready: true, code: '', reason: '' }]
  const paste = async () => {
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    await userEvent.type(screen.getByRole('textbox', { name: /MAC and serial/ }), '000B82ED16CF 20EYZK0JA0ED16CF')
    await userEvent.click(screen.getByRole('radio', { name: 'No user yet' }))
  }

  it('is gone when the site changes: a tick for one address is never sent for another', async () => {
    const routes = {
      [`GET ${B}/phones/setup`]: SETUP({ sites: TWO, address: '1 A Road, Hickory, PA 15340' }), [`GET ${B}/phones/setup?site_id=s1`]: SETUP({ sites: TWO, address: '1 A Road, Hickory, PA 15340' }),
      [`GET ${B}/phones/setup?site_id=s2`]: SETUP({ sites: TWO, site: 's2', address: '2 B Street, Hickory, PA 15340', users: [] }),
      [`POST ${B}/phones`]: () => card(),
    }
    const { calls } = renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes })
    await paste()
    await userEvent.click(await screen.findByRole('checkbox', { name: /I confirm this phone will be at 1 A Road/ }))
    expect(screen.getByRole('checkbox', { name: /1 A Road/ })).toBeChecked()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Site' }), 's2')
    const box = await screen.findByRole('checkbox', { name: /I confirm this phone will be at 2 B Street/ })
    expect(box).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()
    await userEvent.click(box)
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Site' }), 's1')            // back to the first: the tick given for the second is not for this one
    expect(await screen.findByRole('checkbox', { name: /I confirm this phone will be at 1 A Road/ })).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()
    await userEvent.click(screen.getByRole('checkbox', { name: /1 A Road/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1))
    expect(calls.filter((c) => c.method === 'POST')[0].body).toMatchObject({ site_id: 's1', location_confirmed: true })
  })

  it('is asked again for the next phone, and shows nothing of the old address while the new site loads', async () => {
    let release: () => void = () => {}
    const slow = new Promise<PhonesSetup>((r) => { release = () => r(SETUP({ sites: TWO, site: 's2', address: '2 B Street, Hickory, PA 15340', users: [] })) })
    const routes = { [`GET ${B}/phones/setup`]: SETUP({ sites: TWO }), [`GET ${B}/phones/setup?site_id=s1`]: SETUP({ sites: TWO }), [`GET ${B}/phones/setup?site_id=s2`]: () => slow }
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes })
    await paste()
    await confirmAddress()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Site' }), 's2')
    expect(screen.queryByText('1 Mill Road, Asheville, NC 28801')).toBeNull()                      // the old site's address is not shown as the new site's
    const waiting = screen.getByRole('checkbox', { name: /I confirm this phone will be at the address now loading/ })
    expect(waiting).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()
    await act(async () => { release() })
    expect(await screen.findByRole('checkbox', { name: /2 B Street/ })).not.toBeChecked()
  })

  it('is the address of a user’s own 911 number when they have one, and a safety line or an unknown address cannot be chosen', async () => {
    const users = [
      { key: 'u-ada', name: 'Ada Front', extension: '100', has_phone: false, address: '1 Mill Road, Asheville, NC 28801', own_number: '' },
      { key: 'u-lift', name: 'Elevator', extension: '701', has_phone: true, address: '1 Mill Road, Asheville, NC 28801', own_number: '', restricted: 'safety' },
      { key: 'u-line', name: 'Annex line', extension: '300', has_phone: false, address: '9 Other Lane, Asheville, NC 28803', own_number: '+18285550123' },
      { key: 'u-odd', name: 'Odd line', extension: '301', has_phone: false, address: '', own_number: '+18285550199', restricted: 'address_unknown' },
      { key: 'u-out', name: 'Leaving', extension: '302', has_phone: false, address: '1 Mill Road, Asheville, NC 28801', own_number: '', restricted: 'leaving' }]
    renderApp(<AddPhonesPage />, { me: meWith(OWNER), routes: { [`GET ${B}/phones/setup`]: SETUP({ users }), [`GET ${B}/phones/setup?site_id=s1`]: SETUP({ users }) } })
    await userEvent.click(await screen.findByRole('tab', { name: 'Type or paste' }))
    await userEvent.type(screen.getByRole('textbox', { name: /MAC and serial/ }), '000B82ED16CF 20EYZK0JA0ED16CF')
    expect(screen.getByRole('option', { name: /Elevator \(701\).*safety line/ })).toBeDisabled()
    expect(screen.getByRole('option', { name: /Odd line \(301\).*911 address unknown/ })).toBeDisabled()
    expect(screen.getByRole('option', { name: /Leaving \(302\).*being removed/ })).toBeDisabled()
    expect(screen.getByRole('option', { name: /Ada Front/ })).toBeEnabled()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'User' }), 'u-ada')
    await confirmAddress()
    expect(screen.getByRole('button', { name: 'Add' })).toBeEnabled()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'User' }), 'u-line')       // another user: another address, so the tick is gone
    expect(screen.getByText(/shows their own number \(\+18285550123\), which is registered at 9 Other Lane/)).toBeInTheDocument()
    const box = screen.getByRole('checkbox', { name: /I confirm this phone will be at 9 Other Lane, Asheville, NC 28803/ })
    expect(box).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled()
  })
})

describe('removing a phone whose removal stopped', () => {
  it('says the user goes too when the user had already left the phone system, whichever button is pressed', async () => {
    const stopped = card({ created_user: true, user_removable: { ok: true, reason: '' }, error: 'Removal stopped: GDMS did not answer. Remove it again to finish.',
                           enrollment: { state: 'failed', kind: 'remove', steps: ['device_deleted', 'user_unpublished'], waiting_for_publish: false, retrying: false, removal_stopped: true } })
    const plain = card({ id: 'p2', mac: '00:0B:82:A1:B2:C3', user: { key: 'u-x', name: 'Xan New', extension: '103' } })
    const asked: string[] = []
    vi.spyOn(window, 'confirm').mockImplementation((m) => { asked.push(String(m)); return true })
    const routes = { ...NO_EXTENSIONS, [`GET ${B}/phones`]: [stopped, plain], [`GET ${B}/sites`]: [{ id: 's1', slug: 'main', name: 'Main office', address: '', timezone: 'UTC' }],
                     [`DELETE ${B}/phones/p1?with_user=true`]: () => card({ state: 'removing' }), [`DELETE ${B}/phones/p2`]: () => card({ id: 'p2', state: 'removing' }) }
    const { calls } = renderApp(<PhonesPage />, { me: meWith(OWNER), routes })
    await screen.findByText('Ada Front (100)')
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0])                 // the plain button of the stopped one
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path.endsWith('/phones/p1?with_user=true'))).toBe(true))
    expect(asked[0]).toMatch(/and its user Ada Front/)
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[1])                 // the other phone's
    await waitFor(() => expect(asked).toHaveLength(2))
    expect(asked[1]).toContain('The phone will be factory reset, and its password will stop working, so it can’t be used with this extension again.')   // a phone alone
    expect(asked[1]).toContain('Its user and extension stay.')
  })
})

describe('what Remove says it will do, and what it did', () => {
  it('says plainly what will happen to the phone and its password, in each case, with no choice to make', () => {
    const phone = card({ gdms: online, removal: { reset: true, password: 'rotate', others: 0, account: 'delete' } })
    expect(removeSentence(phone, false)).toBe('Remove the phone 00:0B:82:ED:16:CF? The phone will be factory reset, and its password will stop working, so it can’t be used '
      + 'with this extension again. The password stops working at once; waiting for the reset to finish can take up to 5 minutes. Its user and extension stay. The extension gets a new password. Its Grandstream account is deleted: a new phone for this user gets a new one.')
    // No account of PhotonVox's recorded for the extension: the password changes, and the sentence does not promise an account is deleted.
    const noAccount = removeSentence(card({ gdms: online, removal: { reset: true, password: 'rotate', others: 0, account: '' } }), false)
    expect(noAccount).toContain('The extension gets a new password.')
    expect(noAccount).not.toContain('Grandstream account')
    // An account Grandstream had before PhotonVox: nothing is changed, and the sentence says so.
    const theirs = removeSentence(card({ gdms: online, removal: { reset: true, password: 'account_not_ours', others: 0, account: '' } }), false)
    expect(theirs).toContain('had this extension’s account before PhotonVox, so its password is not changed and the account is not deleted')
    expect(theirs).not.toContain('gets a new password')
    expect(removeSentence({ ...phone, gdms: { ...online, status: 'offline' } }, false)).toContain('This phone is offline, so the reset can only happen if it reconnects while PhotonVox waits for it (up to 5 minutes). Its password stops working either way.')
    const shared = removeSentence(card({ gdms: { ...online, status: 'offline' }, removal: { reset: true, password: 'original', others: 1 } }), false)
    expect(shared).toContain('(up to 5 minutes). If the reset does not happen, reset the phone by hand')               // its password is not changed here, so it does not say it stops working
    expect(shared).not.toContain('stops working')
    expect(removeSentence(card({ gdms: online, removal: { reset: true, password: 'shared', others: 1 } }), false)).toContain('shared with 1 other phone, so its password is not changed (that would interrupt them)')
    expect(removeSentence(card({ gdms: online, removal: { reset: true, password: 'shared', others: 2 } }), false)).toContain('shared with 2 other phones, so')
    expect(removeSentence(card({ gdms: online, removal: { reset: true, password: 'original', others: 1 } }), false)).toContain('was there before PhotonVox managed the phone system, so its password is not changed')
    expect(removeSentence(card({ gdms: online, removal: { reset: true, password: 'none', others: 0 } }), false)).toContain('It has no extension, so there is no password to change.')
    for (const password of ['adopted', 'not_enrolled', 'safety_user'] as const) {
      expect(removeSentence(card({ gdms: online, removal: { reset: false, password, others: 0 } }), false)).toContain('PhotonVox did not set this phone up, so it will not be reset and its password is not changed.')
    }
    const handBuilt = ' It was set up by hand before PhotonVox took it over, so any settings made on the phone itself are lost.'
    const convertedPhone = removeSentence(card({ converted: true, gdms: online, removal: { reset: true, password: 'rotate', others: 0, account: 'delete' } }), false)
    expect(convertedPhone).toContain('The phone will be factory reset, and its password will stop working')
    expect(convertedPhone).toContain(handBuilt)
    expect(convertedPhone).toContain('The extension gets a new password. Its Grandstream account is deleted')
    expect(removeSentence(card({ converted: true, gdms: online, removal: { reset: true, password: 'shared', others: 1 } }), false)).toContain(handBuilt)
    expect(removeSentence(card({ gdms: online, removal: { reset: true, password: 'rotate', others: 0 } }), false)).not.toContain('set up by hand')       // a phone PhotonVox added is not
    const withUser = removeSentence(card({ user: { key: 'u-x', name: 'Xan New', extension: '103' } }), true)
    expect(withUser).toContain('The phone will be factory reset, and its password will stop working')
    expect(withUser).toContain('the extension number can be used again')
    expect(removeSentence(card({ user: null }), true)).toContain('Its user and extension stay')                      // "with the user" for a phone with no user: the phone alone
  })

  it('watches a removal until it has finished and then says what happened to the phone and its password; there is nothing to tick', async () => {
    let phones = [card({ gdms: online, removal: { reset: true, password: 'rotate', others: 0 } })]
    let polls = 0
    const finished = card({ state: 'removed', enrollment: { state: 'done', kind: 'remove', steps: [], waiting_for_publish: false, retrying: false, result: {
      reset: { code: 'reset', text: 'The phone was reset (GDMS confirmed).' }, credential: { code: 'rotated', text: 'Its password no longer works. Its Grandstream account was deleted; a new phone for this user gets a new one.' } } } })
    let recent: PhoneCard[] = []
    const routes = {
      ...NO_EXTENSIONS, [`GET ${B}/phones`]: () => phones, [`GET ${B}/sites`]: [], [`GET ${B}/phones/removed`]: () => recent,
      [`DELETE ${B}/phones/p1`]: () => { phones = []; return null },
      [`GET ${B}/phones/p1`]: () => { if (++polls < 2) return card({ state: 'removing' }); recent = [finished]; return finished },
    }
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(<PhonesPage pollMs={20} />, { me: meWith(OWNER), routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(confirm.mock.calls[0][0]).toContain('The phone will be factory reset, and its password will stop working')
    expect(confirm.mock.calls[0][0]).toContain('waiting for the reset to finish can take up to 5 minutes.')
    const result = await screen.findByTestId('removal-result')
    expect(result).toHaveTextContent('Phone 00:0B:82:ED:16:CF was removed.')
    expect(result).toHaveTextContent('The phone was reset (GDMS confirmed).')
    expect(result).toHaveTextContent('Its password no longer works. Its Grandstream account was deleted; a new phone for this user gets a new one.')
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.getByRole('status', { name: 'Removed phones' })).toContainElement(result)             // the live region, so the result is read out
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByTestId('removal-result')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Added through Grandstream GDMS' })).toHaveFocus()      // focus is not left on the page body
  })

  describe('what a removal came to, after the page that asked for it is gone', () => {
    const finished = (text = 'This extension is shared with 1 other phone, so its password was not changed. The removed phone may still hold the password. Reset it by hand.') =>
      card({ state: 'removed', enrollment: { state: 'done', kind: 'remove', steps: [], waiting_for_publish: false, retrying: false, result: {
        reset: { code: 'requested', text: 'A reset was requested but the phone is offline.' }, credential: { code: 'shared', text } } } })
    const routesWith = (recent: () => PhoneCard[], phones: () => PhoneCard[] = () => []) => ({
      ...NO_EXTENSIONS, [`GET ${B}/phones`]: phones, [`GET ${B}/sites`]: [], [`GET ${B}/phones/removed`]: recent })

    it('shows the recent removals when the page opens, a removal this page did not ask for included, until each is dismissed (and stays dismissed)', async () => {
      localStorage.clear()
      const first = renderApp(<PhonesPage pollMs={20} />, { me: meWith(OWNER), routes: routesWith(() => [finished()]) })
      const result = await screen.findByTestId('removal-result')
      expect(result).toHaveTextContent('Reset it by hand.')
      expect(document.body).toHaveFocus()                                                                  // opening the page does not move focus
      await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
      first.unmount()
      renderApp(<PhonesPage pollMs={20} />, { me: meWith(OWNER), routes: routesWith(() => [finished()]) })
      await screen.findByText('No phones added yet.', { exact: false })
      expect(screen.queryByTestId('removal-result')).toBeNull()
    })

    it('follows a removal someone else started, and puts focus on its result when the button that was pressed has gone', async () => {
      localStorage.clear()
      let state: 'removing' | 'removed' = 'removing'
      renderApp(<PhonesPage pollMs={20} />, { me: meWith(OWNER),
        routes: routesWith(() => (state === 'removed' ? [finished()] : []), () => (state === 'removing' ? [card({ state: 'removing' })] : [])) })
      expect(await screen.findByText('Removing…')).toBeInTheDocument()
      expect(screen.queryByTestId('removal-result')).toBeNull()
      state = 'removed'
      expect(await screen.findByTestId('removal-result')).toHaveTextContent('Reset it by hand.')
      await waitFor(() => expect(screen.getByRole('status', { name: 'Removed phones' })).toHaveFocus())
    })
  })

  it('says a reset that was only requested, and what a removal that stopped needs, without a result', async () => {
    let phones = [card({ gdms: online, removal: { reset: true, password: 'shared', others: 1 } }), card({ id: 'p2', mac: '00:0B:82:A1:B2:C3', gdms: online, removal: { reset: true, password: 'rotate', others: 0 } })]
    const done = card({ state: 'removed', enrollment: { state: 'done', kind: 'remove', steps: [], waiting_for_publish: false, retrying: false, result: {
      reset: { code: 'requested', text: 'A reset was requested but the phone is offline; GDMS may apply it when the phone reconnects. Reset it by hand if it goes anywhere else.' },
      credential: { code: 'shared', text: 'This extension is shared with 1 other phone, so its password was not changed. The removed phone may still hold the password. Reset it by hand.' } } } })
    let recent: PhoneCard[] = []
    const stopped = card({ id: 'p2', mac: '00:0B:82:A1:B2:C3', error: 'Removal stopped: The phone system’s engine did not answer. Remove it again to finish.',
      enrollment: { state: 'failed', kind: 'remove', steps: ['reset_requested', 'reset_checked', 'device_deleted'], waiting_for_publish: false, retrying: false, removal_stopped: true } })
    const routes = {
      ...NO_EXTENSIONS, [`GET ${B}/phones`]: () => phones, [`GET ${B}/sites`]: [],
      [`GET ${B}/phones/removed`]: () => recent,
      [`DELETE ${B}/phones/p1`]: () => { phones = phones.filter((p) => p.id !== 'p1'); recent = [done]; return null }, [`GET ${B}/phones/p1`]: done,
      [`DELETE ${B}/phones/p2`]: () => { phones = [stopped]; return null }, [`GET ${B}/phones/p2`]: stopped,
    }
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(<PhonesPage pollMs={20} />, { me: meWith(OWNER), routes })
    await screen.findAllByRole('button', { name: 'Remove' })
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0])
    const result = await screen.findByTestId('removal-result')
    expect(result).toHaveTextContent('the phone is offline; GDMS may apply it when the phone reconnects')
    expect(result).toHaveTextContent('shared with 1 other phone')
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))                                    // the second phone: its removal stops
    expect(await screen.findByText(/Removal stopped: The phone system’s engine did not answer/)).toBeInTheDocument()
    expect(screen.getAllByTestId('removal-result')).toHaveLength(1)                                           // no result for a removal that has not finished
    expect(screen.getByRole('button', { name: 'Remove' })).toBeInTheDocument()                                // Remove again
  })
})
