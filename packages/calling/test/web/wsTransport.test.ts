// src/web/wsTransport.ts over a fake WebSocket class (the browser's API shape): the subprotocol must be agreed, frames before a handler
// are kept, binary frames are dropped, and the close code reaches the client.
import { describe, expect, it } from 'vitest'
import { wsTransport } from '../../src/web/wsTransport'

class FakeWebSocket {
  static made: FakeWebSocket[] = []
  readonly url: string
  readonly protocols: string | string[]
  protocol = ''
  sent: string[] = []
  closed: [number | undefined, string | undefined] | undefined
  onopen: (() => void) | null = null
  onmessage: ((e: { data: unknown }) => void) | null = null
  onclose: ((e: { code: number; reason: string }) => void) | null = null

  constructor(url: string, protocols: string | string[]) {
    this.url = url
    this.protocols = protocols
    FakeWebSocket.made.push(this)
  }

  send(t: string): void {
    this.sent.push(t)
  }

  close(code?: number, reason?: string): void {
    this.closed = [code, reason]
  }

  open(protocol: string): void {
    this.protocol = protocol
    this.onopen?.()
  }
}

const transport = wsTransport(FakeWebSocket as unknown as typeof WebSocket)
const last = (): FakeWebSocket => FakeWebSocket.made.at(-1) as FakeWebSocket

describe('wsTransport', () => {
  it('opens with the subprotocol, sends, receives text, drops binary, and passes the close code on', async () => {
    const p = transport.open('wss://10.10.0.60:8443/v1/device', 'photonvox.calling.v1')
    const ws = last()
    expect([ws.url, ws.protocols]).toEqual(['wss://10.10.0.60:8443/v1/device', 'photonvox.calling.v1'])
    ws.open('photonvox.calling.v1')
    const socket = await p
    ws.onmessage?.({ data: 'early' })
    ws.onmessage?.({ data: new ArrayBuffer(2) })
    const got: string[] = []
    socket.onMessage((t) => got.push(t))
    ws.onmessage?.({ data: 'later' })
    expect(got).toEqual(['early', 'later'])
    socket.send('{"x":1}')
    expect(ws.sent).toEqual(['{"x":1}'])
    const closes: [number, string][] = []
    socket.onClose((c, r) => closes.push([c, r]))
    socket.close()
    expect(ws.closed).toEqual([1000, undefined])
    socket.close(4000, 'bye')
    expect(ws.closed).toEqual([4000, 'bye'])
    ws.onclose?.({ code: 4410, reason: '' })
    expect(closes).toEqual([[4410, '']])
  })

  it('a close before any handler is set is not an error', async () => {
    const p = transport.open('wss://x.example/v1/device', 'photonvox.calling.v1')
    last().open('photonvox.calling.v1')
    await p
    expect(() => last().onclose?.({ code: 1006, reason: '' })).not.toThrow()
  })

  it('refuses a link where the gateway did not agree to the subprotocol', async () => {
    const p = transport.open('wss://x.example/v1/device', 'photonvox.calling.v1')
    last().open('')
    await expect(p).rejects.toThrow('did not agree to the subprotocol')
    expect(last().closed).toEqual([1000, undefined])
  })

  it('refuses a link that closes before it opens', async () => {
    const p = transport.open('wss://x.example/v1/device', 'photonvox.calling.v1')
    last().onclose?.({ code: 1006, reason: '' })
    await expect(p).rejects.toThrow('closed before it opened (1006)')
  })

  it("uses the page's WebSocket by default", () => {
    expect(typeof wsTransport().open).toBe('function')
  })
})
