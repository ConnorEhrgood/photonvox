import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { NEW_CODE } from '../api/fixtures'
import type { NewPairingCode } from '../api/types'
import { QrCode } from '../components/QrCode'
import { rasterize, readQr } from '../test/qrRead'
import { PairingCodeView } from './UsersApp'

// The pairing panel's QR code (A3 lane Q): the picture on the page, read back by a decoder, is the link the app opens (docs/A3-ANDROID.md, "The pairing link").

const soon = (ms: number, over: Partial<NewPairingCode> = {}): NewPairingCode => ({ ...NEW_CODE, expires_at: new Date(Date.now() + ms).toISOString(), expires_in: Math.max(0, Math.round(ms / 1000)), ...over })

/** What the page draws, read back as a scanner would: the path's modules, black on white, at 4 pixels a module. */
function scan(): string | null {
  const svg = screen.getByRole('img', { name: /QR code/u })
  const [, , w] = svg.getAttribute('viewBox')!.split(' ').map(Number)
  const { lum, side } = rasterize(svg.querySelector('path')!.getAttribute('d')!, w!, 4)
  return readQr(lum, side)
}

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('the pairing panel', () => {
  it('draws a QR code that reads back as the app link, beside the code to type', () => {
    render(<PairingCodeView code={soon(900_000)} />)
    expect(scan()).toBe(NEW_CODE.app_link)
    expect(NEW_CODE.app_link).toMatch(/^photonvox:\/\/pair\?c=[A-HJ-NP-Z2-9]{8}&a=[^&]+&g=[^&]+$/u)
    expect(screen.getByText('Enter this code in the app')).toBeInTheDocument()
    expect(screen.getByLabelText('Pairing code')).toHaveTextContent('K7MP-Q2XR')
    expect(screen.getByRole('timer')).toHaveTextContent(/Expires in 1[45]:\d\d/u)
  })

  it('a link with a gateway pin (+ and / encoded) reads back whole', () => {
    const link = 'photonvox://pair?c=K7MPQ2XR&a=http%3A%2F%2F192.168.1.20%3A8113&g=wss%3A%2F%2F10.10.0.60%3A8443%2Fv1%2Fdevice&p=n4bQgYhMfWWaL%2BqgxVrQFaO%2FTxsrC4Is0V1sFbDwCgg%3D'
    render(<PairingCodeView code={soon(900_000, { app_link: link })} />)
    expect(scan()).toBe(link)
    expect(screen.getByText(link)).toBeInTheDocument()        // under "Links", for copying by hand
  })

  it('shows the app link and the web link under Links', () => {
    render(<PairingCodeView code={soon(900_000)} />)
    const links = screen.getByText('Links').closest('details')!
    expect(links).not.toHaveAttribute('open')
    expect(within(links).getByText(NEW_CODE.app_link!)).toBeInTheDocument()
    expect(within(links).getByText(NEW_CODE.payload)).toBeInTheDocument()
  })

  it('from an API without the app link, draws the web link, which the app also takes', () => {
    render(<PairingCodeView code={soon(900_000, { app_link: undefined })} />)
    expect(scan()).toBe(NEW_CODE.payload)
    expect(screen.getAllByText(NEW_CODE.payload)).toHaveLength(1)      // not listed twice
  })

  it('copies the app link, and says when it could not', async () => {
    const writeText = vi.fn(async () => {})
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<PairingCodeView code={soon(900_000)} />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(writeText).toHaveBeenCalledExactlyOnceWith(NEW_CODE.app_link)
    expect(await screen.findByText('Link copied.')).toBeInTheDocument()
    writeText.mockRejectedValueOnce(new Error('denied'))
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(await screen.findByText(/Couldn’t copy/u)).toBeInTheDocument()
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })       // a page on plain http has none
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(await screen.findByText(/Couldn’t copy/u)).toBeInTheDocument()
  })

  it('counts down, and when the code expires the code, the QR code and the links are gone', () => {
    vi.useFakeTimers()
    render(<PairingCodeView code={soon(2500)} />)
    expect(screen.getByRole('timer')).toHaveTextContent('Expires in 0:03')
    expect(screen.getByRole('img', { name: /QR code/u })).toBeInTheDocument()
    act(() => { vi.advanceTimersByTime(1000) })
    expect(screen.getByRole('timer')).toHaveTextContent('Expires in 0:02')
    act(() => { vi.advanceTimersByTime(2000) })
    expect(screen.getByRole('alert')).toHaveTextContent('Expired')
    for (const gone of [screen.queryByRole('img'), screen.queryByLabelText('Pairing code'), screen.queryByText('Links'), screen.queryByRole('button', { name: 'Copy link' }),
      screen.queryByText(/photonvox:\/\//u), screen.queryByRole('timer')]) expect(gone).toBeNull()
    expect(document.body.textContent).not.toContain('K7MP')
  })

  it('a code that is already expired is never drawn', () => {
    render(<PairingCodeView code={soon(-1000)} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Expired')
    expect(screen.queryByRole('img')).toBeNull()
    expect(document.body.textContent).not.toContain('K7MP')
  })

  it('counts from the server\'s expires_in, so an admin\'s clock that is an hour ahead still sees a fresh code', () => {
    const skewed = soon(-3_600_000, { expires_in: 899 })          // expires_at is an hour gone by this browser's clock
    render(<PairingCodeView code={skewed} />)
    expect(screen.getByRole('img', { name: /QR code/u })).toBeInTheDocument()
    expect(screen.getByRole('timer')).toHaveTextContent(/Expires in 14:5\d/u)
    expect(screen.getByLabelText('Pairing code')).toHaveTextContent('K7MP-Q2XR')
  })

  it('a clock that is behind does not stretch the code past what the server said', () => {
    vi.useFakeTimers()
    render(<PairingCodeView code={soon(7_200_000, { expires_in: 2 })} />)         // expires_at two hours ahead by this clock, 2 s by the server's
    expect(screen.getByRole('timer')).toHaveTextContent('Expires in 0:02')
    act(() => { vi.advanceTimersByTime(2500) })
    expect(screen.getByRole('alert')).toHaveTextContent('Expired')
  })

  it('an expires_in of 0 is expired whatever the clock says', () => {
    render(<PairingCodeView code={soon(900_000, { expires_in: 0 })} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Expired')
    expect(screen.queryByRole('img')).toBeNull()
  })

  it('tells its owner once when the code expires, so the code can be dropped from the owner\'s state', () => {
    vi.useFakeTimers()
    const onExpire = vi.fn()
    render(<PairingCodeView code={soon(2500)} onExpire={onExpire} />)
    expect(onExpire).not.toHaveBeenCalled()
    act(() => { vi.advanceTimersByTime(5000) })
    expect(onExpire).toHaveBeenCalledOnce()
  })

  it('asks the network for nothing and keeps nothing in the browser', () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    const open = vi.spyOn(XMLHttpRequest.prototype, 'open')
    const { unmount } = render(<PairingCodeView code={soon(900_000)} />)
    expect(scan()).toBe(NEW_CODE.app_link)
    unmount()
    expect(fetch).not.toHaveBeenCalled()
    expect(open).not.toHaveBeenCalled()
    expect(localStorage.length + sessionStorage.length).toBe(0)
    expect(document.body.textContent).toBe('')                 // and nothing left on the page
  })

  it('is printed alone, black on white, without its buttons (app.css)', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(`${__dirname}/../app.css`, 'utf8')
    const print = css.slice(css.indexOf('@media print'))
    expect(print).toMatch(/body \* \{ visibility: hidden/u)
    expect(print).toMatch(/\.pv-pair, \.pv-pair \* \{ visibility: visible/u)
    expect(print).toMatch(/\.pv-pair \.pv-noprint \{ display: none/u)
    expect(print).toMatch(/print-color-adjust: exact/u)                 // the panel's own white and black, even where the browser drops backgrounds
    render(<PairingCodeView code={soon(900_000)} />)
    expect(screen.getByRole('button', { name: 'Copy link' }).closest('.pv-noprint')).not.toBeNull()
    expect(screen.getByText('Links').closest('.pv-noprint')).not.toBeNull()
    expect(screen.getByRole('img', { name: /QR code/u })).toHaveAttribute('shape-rendering', 'crispEdges')
  })
})

describe('QrCode', () => {
  it('is black on white in every theme, with a label, and draws nothing for text too long for a code', () => {
    const { container, rerender } = render(<QrCode text="hello" label="Code" size={100} />)
    const svg = screen.getByRole('img', { name: 'Code' })
    expect(svg).toHaveAttribute('viewBox', '0 0 29 29')            // version 1 (21 modules) and the 4-module quiet zone on each side
    expect(svg.querySelector('rect')).toHaveAttribute('fill', '#fff')
    expect(svg.querySelector('path')).toHaveAttribute('fill', '#000')
    expect(svg).toHaveAttribute('width', '100')
    rerender(<QrCode text={'x'.repeat(3000)} label="Code" />)
    expect(container.querySelector('svg')).toBeNull()
    rerender(<QrCode text="hello" label="Code" />)
    expect(screen.getByRole('img')).toHaveAttribute('width', '256')
  })
})
