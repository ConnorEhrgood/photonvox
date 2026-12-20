// What App.tsx shows: each native module's cheapest call and what came back, so a built APK on a phone says whether the Kotlin side is
// linked (a stub answers 'not_implemented'; a real module answers its value).

import type { Native } from './native/contract'

export interface SelfTestRow {
  module: string
  call: string
  /** 'ok' with the value, or the error code ('not_implemented' for a stub). */
  outcome: 'ok' | 'error'
  detail: string
}

const show = (v: unknown): string => {
  if (v === undefined) return 'done' // a void method
  const s = typeof v === 'string' ? v : JSON.stringify(v)
  return s.length > 60 ? `${s.slice(0, 57)}...` : s
}

async function row(module: string, call: string, run: () => Promise<unknown>): Promise<SelfTestRow> {
  try {
    return { module, call, outcome: 'ok', detail: show(await run()) }
  } catch (e) {
    const code = (e as { code?: unknown }).code
    return { module, call, outcome: 'error', detail: typeof code === 'string' ? code : String((e as Error).message ?? e) }
  }
}

export function runSelfTest(n: Native): Promise<SelfTestRow[]> {
  return Promise.all([
    row('PVKeystore', 'hasKey("pv-selftest")', () => n.keystore.hasKey('pv-selftest')),
    row('PVSecureStore', 'get("pv_selftest")', () => n.secureStore.get('pv_selftest')),
    row('PVSocket', 'close(0, 1000)', () => n.socket.close(0, 1000, '')),
    row('PVTelecom', 'getAudioRoutes()', () => n.telecom.getAudioRoutes()),
    row('PVForeground', 'stop()', () => n.foreground.stop()),
    row('PVDevice', 'getModel()', () => n.device.getModel()),
    row('PVPush', 'getToken()', () => n.push.getToken()),
  ])
}
