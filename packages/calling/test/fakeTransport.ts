// A Transport with sockets the test drives from the gateway's side (docs/A1-PLAN.md §11.1 test fakes).
import type { Socket, Transport } from '../src/core/signaling/transport'

export class FakeSocket implements Socket {
  readonly sent: string[] = []
  closedWith: number | undefined
  /** Sees each frame the device sends (the fake gateway answers here). */
  onSend: ((text: string) => void) | undefined
  private message: ((text: string) => void) | undefined
  private closed: ((code: number, reason: string) => void) | undefined

  send(text: string): void {
    if (this.closedWith !== undefined) throw new Error('send on a closed socket')
    this.sent.push(text)
    this.onSend?.(text)
  }

  close(code = 1000): void {
    if (this.closedWith !== undefined) return
    this.closedWith = code
    this.closed?.(code, '')
  }

  onMessage(cb: (text: string) => void): void {
    this.message = cb
  }

  onClose(cb: (code: number, reason: string) => void): void {
    this.closed = cb
  }

  /** The gateway sends a frame (an object is JSON-encoded). */
  deliver(frame: unknown): void {
    this.message?.(typeof frame === 'string' ? frame : JSON.stringify(frame))
  }

  /** The gateway closes the link with `code`. */
  drop(code: number): void {
    if (this.closedWith !== undefined) return
    this.closedWith = code
    this.closed?.(code, '')
  }

  /** What the device sent, parsed. */
  frames(): { id: string; type: string; ts: string; body: Record<string, unknown> }[] {
    return this.sent.map((t) => JSON.parse(t) as { id: string; type: string; ts: string; body: Record<string, unknown> })
  }
}

type Plan = 'open' | 'refuse' | 'hang'

export class FakeTransport implements Transport {
  readonly opened: { url: string; protocol: string; socket: FakeSocket }[] = []
  /** What the next opens do, in order; then each opens. */
  plan: Plan[] = []
  /** Called with each socket once it is open (the fake gateway attaches here). */
  onOpen: ((s: FakeSocket) => void) | undefined
  private hanging: ((s: FakeSocket) => void)[] = []

  open(url: string, protocol: string): Promise<Socket> {
    const p = this.plan.shift() ?? 'open'
    if (p === 'refuse') return Promise.reject(new Error('refused'))
    const socket = new FakeSocket()
    if (p === 'hang') return new Promise((resolve) => this.hanging.push((s) => resolve(s)))
    this.opened.push({ url, protocol, socket })
    queueOpen(() => this.onOpen?.(socket))
    return Promise.resolve(socket)
  }

  /** Lets the oldest hanging open finish now (late). */
  release(): FakeSocket {
    const socket = new FakeSocket()
    const r = this.hanging.shift()
    if (r === undefined) throw new Error('nothing hangs')
    r(socket)
    return socket
  }

  get last(): FakeSocket {
    const s = this.opened.at(-1)
    if (s === undefined) throw new Error('nothing opened')
    return s.socket
  }
}

/** Runs `f` after the open resolves and the client has attached its handlers (two microtask turns). */
function queueOpen(f: () => void): void {
  void Promise.resolve().then(() => Promise.resolve()).then(f)
}
