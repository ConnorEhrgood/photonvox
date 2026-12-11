// The signaling Transport over the browser's WebSocket (docs/A1-PLAN.md §11.1). The gateway must agree to the subprotocol; a link where it
// did not is closed and counts as a failed open. Binary frames are not part of the protocol and are dropped.

import type { Socket, Transport } from '../core/signaling/transport'

type WebSocketClass = new (url: string, protocols: string | string[]) => WebSocket

export function wsTransport(Ws: WebSocketClass = globalThis.WebSocket): Transport {
  return {
    open: (url, protocol) =>
      new Promise<Socket>((resolve, reject) => {
        const ws = new Ws(url, protocol)
        let opened = false
        let message: ((text: string) => void) | undefined
        let closed: ((code: number, reason: string) => void) | undefined
        const early: string[] = []
        ws.onmessage = (e: MessageEvent) => {
          if (typeof e.data !== 'string') return
          if (message === undefined) early.push(e.data)
          else message(e.data)
        }
        ws.onclose = (e: CloseEvent) => {
          if (opened) closed?.(e.code, e.reason)
          else reject(new Error(`the link closed before it opened (${e.code})`))
        }
        ws.onopen = () => {
          if (ws.protocol !== protocol) {
            reject(new Error('the gateway did not agree to the subprotocol'))
            ws.close(1000)
            return
          }
          opened = true
          resolve({
            send: (text) => ws.send(text),
            close: (code = 1000, reason) => ws.close(code, reason),
            onMessage: (cb) => {
              message = cb
              for (const text of early.splice(0)) cb(text)
            },
            onClose: (cb) => {
              closed = cb
            },
          })
        }
      }),
  }
}
