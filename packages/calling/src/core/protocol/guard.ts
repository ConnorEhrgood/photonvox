// The runtime check of contract/calling/v1 (docs/A1-PLAN.md §11.1): no dependencies, no DOM. A frame passes only if it is one message
// the receiving side accepts, with every field the contract requires, in the contract's form, and nothing else at any depth. A refusal
// names the field as a JSON pointer ("/body/sig"); a missing or unknown property is named itself, not its object; the reason never quotes
// the value. test/contract.test.ts holds it to ajv on every sample and invalid case, and gateway/internal/protocol's Decode is held to the
// same files, so the two ends refuse the same frames for the same field.

import {
  BYE_REASONS, CANCEL_REASONS, DECLINE_REASONS, ERROR_CODES, LINE_REASONS, MAX_FRAME_BYTES, MAX_LISTED_CALLS, MAX_SDP, PLATFORMS, PRESENCE_STATES,
  PROGRESS_STATES, REOFFER_PURPOSES, RESUMED_STATES, RING_MODES, SIGNED_OUT_REASONS, TRANSFER_STATES,
} from './messages'
import type { ToDevice, ToGateway } from './messages'

/** Which side receives the frame: the contract's to_gateway (a device sent it) and to_device (the gateway sent it). */
export type Direction = 'to_gateway' | 'to_device'

export type Guarded<T> =
  | { readonly ok: true; readonly message: T }
  | { readonly ok: false; readonly field: string; readonly reason: string }

/** A string's form: the schema's pattern (test/contract.test.ts compares the source) and its length in code points (max 0: no limit). */
export interface Form { readonly re: RegExp; readonly min: number; readonly max: number }
const form = (re: RegExp, min: number, max: number): Form => ({ re, min, max })

export const FORMS = {
  id: form(/^[A-Za-z0-9_-]{1,64}$/u, 0, 0),
  timestamp: form(/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$/u, 0, 0),
  uuid: form(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/u, 0, 0),
  nonce: form(/^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/u, 0, 0),
  signature: form(/^[A-Za-z0-9_-]{85}[AQgw]$/u, 0, 0),
  sdp: form(/^v=0/u, 0, MAX_SDP),
  dialed: form(/^\+?[0-9*#]{1,32}$/u, 0, 0),
  digits: form(/^[0-9*#A-D]{1,32}$/u, 0, 0),
  slot: form(/^[0-9]{1,4}$/u, 0, 0),
  user_key: form(/^[a-z0-9][a-z0-9_-]{0,39}$/u, 0, 0),
  extension: form(/^[1-8][0-9]{1,4}$/u, 0, 0),
  label: form(/^[^<>%\x00-\x1f\x7f]+$/u, 1, 100),
  sentence: form(/^[^\x00-\x1f\x7f]+$/u, 1, 300),
  feature: form(/^[a-z][a-z0-9_]{0,31}$/u, 0, 0),
  app_version: form(/^[0-9A-Za-z][0-9A-Za-z.+_-]{0,39}$/u, 0, 0),
  session: form(/^[A-Za-z0-9_-]{8,64}$/u, 0, 0),
  caller_number: form(/^[0-9A-Za-z+*#._-]{1,64}$/u, 0, 0),
  caller_name: form(/^[^\x00-\x1f\x7f]+$/u, 1, 80),
  ice_url: form(/^(stun|stuns|turn|turns):[!-~]+$/u, 0, 256),
  ice_token: form(/^[!-~]+$/u, 1, 128),
} as const

// ---- the walk: the first refusal wins, and later checks change nothing ----

class Walk {
  failure: { readonly field: string; readonly reason: string } | undefined
  fail(field: string, reason: string): void {
    this.failure ??= { field, reason }
  }
}

type Check = (w: Walk, v: unknown, at: string) => void

/** One JSON object being read: every key it has must be read, or done() refuses the first left over. */
class Obj {
  readonly w: Walk
  readonly at: string
  readonly value: Readonly<Record<string, unknown>>
  readonly read = new Set<string>()

  constructor(w: Walk, v: unknown, at: string) {
    const isObject = typeof v === 'object' && v !== null && !Array.isArray(v)
    if (!isObject) w.fail(at, 'must be an object')
    this.w = w
    this.at = at
    this.value = isObject ? (v as Record<string, unknown>) : {}
  }

  path(key: string): string {
    return `${this.at}/${key.replaceAll('~', '~0').replaceAll('/', '~1')}`
  }

  has(key: string): boolean {
    return Object.hasOwn(this.value, key)
  }

  req(key: string, check: Check): void {
    this.read.add(key)
    if (this.has(key)) check(this.w, this.value[key], this.path(key))
    else this.w.fail(this.path(key), 'is required')
  }

  opt(key: string, check: Check): void {
    this.read.add(key)
    if (this.has(key)) check(this.w, this.value[key], this.path(key))
  }

  /** The schema's `false`: the key must not be there. */
  absent(key: string, reason: string): void {
    this.read.add(key)
    if (this.has(key)) this.w.fail(this.path(key), reason)
  }

  done(): void {
    const extra = Object.keys(this.value).filter((k) => !this.read.has(k)).sort()
    if (extra.length > 0) this.w.fail(this.path(extra[0] as string), 'is not a field here')
  }
}

const str = (f: Form): Check => (w, v, at) => {
  if (typeof v !== 'string') return w.fail(at, 'must be a string')
  const n = Array.from(v).length
  if (n < f.min || (f.max > 0 && n > f.max)) return w.fail(at, `must be ${f.min} to ${f.max} characters`)
  if (!f.re.test(v)) w.fail(at, "is not in the contract's form")
}

const anyString: Check = (w, v, at) => {
  if (typeof v !== 'string') w.fail(at, 'must be a string')
}

const oneOf = (values: readonly string[]): Check => (w, v, at) => {
  if (typeof v !== 'string' || !values.includes(v)) w.fail(at, `must be one of ${values.join(', ')}`)
}

/** A whole number in [min, max]. As in JSON Schema, 40.0 is the integer 40 (JSON.parse reads it so anyway). */
const int = (min: number, max: number): Check => (w, v, at) => {
  if (typeof v !== 'number') return w.fail(at, 'must be a number')
  if (!Number.isInteger(v)) return w.fail(at, 'must be a whole number')
  if (v < min || v > max) w.fail(at, `must be ${min} to ${max}`)
}

const bool: Check = (w, v, at) => {
  if (typeof v !== 'boolean') w.fail(at, 'must be true or false')
}

/** A list of min to max items; unique is used only for lists of strings. */
const list = (item: Check, min: number, max: number, unique: boolean): Check => (w, v, at) => {
  if (!Array.isArray(v)) return w.fail(at, 'must be a list')
  if (v.length < min || v.length > max) return w.fail(at, `must hold ${min} to ${max} items`)
  v.forEach((x, i) => item(w, x, `${at}/${i}`))
  if (unique && new Set(v).size !== v.length) w.fail(at, 'must not repeat an item')
}

const obj = (read: (o: Obj) => void): Check => (w, v, at) => {
  const o = new Obj(w, v, at)
  read(o)
  o.done()
}

// ---- the contract's parts ----

const uuid = str(FORMS.uuid)
const timestamp = str(FORMS.timestamp)
const sdp = str(FORMS.sdp)
const slot = str(FORMS.slot)
const features = list(str(FORMS.feature), 0, 32, true)
const empty = obj(() => {})

const iceServer = obj((o) => {
  o.req('urls', list(str(FORMS.ice_url), 1, 4, false))
  o.opt('username', str(FORMS.ice_token))
  o.opt('credential', str(FORMS.ice_token))
  if (o.has('credential') && !o.has('username')) o.w.fail(o.path('username'), 'is required with a credential')
})

const iceConfig = (o: Obj): void => {
  o.req('servers', list(iceServer, 0, 8, false))
  o.req('ttl_s', int(60, 86400))
}

const lineState = (o: Obj): void => {
  o.req('user', str(FORMS.user_key))
  o.req('extension', str(FORMS.extension))
  o.req('name', str(FORMS.label))
  o.req('ring', oneOf(RING_MODES))
  o.req('state', oneOf(['ready', 'unavailable']))
  if (o.value['state'] === 'ready') o.absent('reason', 'must be left out while the line is ready')
  else o.req('reason', oneOf(LINE_REASONS))
}

const presenceState = obj((o) => {
  o.req('extension', str(FORMS.extension))
  o.req('state', oneOf(PRESENCE_STATES))
  o.req('since', timestamp)
})

const parkedCall = obj((o) => {
  o.req('slot', slot)
  o.req('since', timestamp)
  o.opt('from', obj((f) => {
    f.req('number', str(FORMS.caller_number))
    f.opt('name', str(FORMS.caller_name))
  }))
})

/** An ack's result, told apart as the schema's $defs/result does: session, servers, sdp, slot, states, otherwise empty. */
const result: Check = obj((o) => {
  if (o.has('session')) {
    o.req('session', str(FORMS.session))
    o.req('line', obj(lineState))
    o.req('features', features)
    o.req('limits', obj((l) => {
      l.req('calls', int(1, 10))
      l.req('message_bytes', int(1024, 1048576))
    }))
    o.req('ice', obj(iceConfig))
    o.req('calls', list(obj((c) => {
      c.req('call_id', uuid)
      c.req('state', oneOf(RESUMED_STATES))
    }), 0, MAX_LISTED_CALLS, false))
  } else if (o.has('servers')) {
    iceConfig(o)
  } else if (o.has('sdp')) {
    o.req('sdp', sdp)
  } else if (o.has('slot')) {
    o.req('slot', (w, v, at) => {
      if (v !== null) slot(w, v, at)
    })
  } else if (o.has('states')) {
    o.req('states', list(presenceState, 0, 2000, false))
    o.req('parked', list(parkedCall, 0, 100, false))
  }
})

const ack = obj((o) => {
  o.req('ack', str(FORMS.id))
  o.req('ok', bool)
  if (o.value['ok'] === true) {
    o.req('result', result)
    o.absent('error', 'must be left out when ok is true')
  } else {
    o.req('error', obj((e) => {
      e.req('code', oneOf(ERROR_CODES))
      e.req('detail', str(FORMS.sentence))
      e.opt('sip_status', int(300, 699))
      e.opt('retry_after_ms', int(1, 3600000))
    }))
    o.absent('result', 'must be left out when ok is false')
  }
})

const bye = obj((o) => {
  o.req('call_id', uuid)
  o.opt('reason', oneOf(BYE_REASONS))
  o.opt('sip_status', int(300, 699))
})

const reoffer = obj((o) => {
  o.req('call_id', uuid)
  o.req('sdp', sdp)
  o.req('purpose', oneOf(REOFFER_PURPOSES))
})

const callIdAnd = (more: (o: Obj) => void): Check => obj((o) => {
  o.req('call_id', uuid)
  more(o)
})

const TO_GATEWAY: ReadonlyMap<string, Check> = new Map<string, Check>([
  ['connect', obj((o) => {
    o.req('device_id', uuid)
    o.req('sig', str(FORMS.signature))
    o.req('platform', oneOf(PLATFORMS))
    o.req('app_version', str(FORMS.app_version))
    o.opt('resume', list(uuid, 0, MAX_LISTED_CALLS, true))
  })],
  ['ice', empty],
  ['call', callIdAnd((o) => { o.req('to', str(FORMS.dialed)); o.req('sdp', sdp) })],
  ['answer', callIdAnd((o) => o.req('sdp', sdp))],
  ['decline', callIdAnd((o) => o.req('reason', oneOf(DECLINE_REASONS)))],
  ['cancel', callIdAnd(() => {})],
  ['bye', bye],
  ['reoffer', reoffer],
  ['dtmf', callIdAnd((o) => { o.req('digits', str(FORMS.digits)); o.req('duration_ms', int(40, 400)) })],
  ['transfer', callIdAnd((o) => {
    if (o.has('replaces')) {
      o.req('replaces', uuid)
      o.absent('to', 'must be left out of an attended transfer')
    } else {
      o.req('to', str(FORMS.dialed))
    }
  })],
  ['park', callIdAnd(() => {})],
  ['pickup', callIdAnd((o) => { o.req('slot', slot); o.req('sdp', sdp) })],
  ['presence_watch', obj((o) => { o.opt('stale', bool); o.opt('parties', bool) })],
  ['presence_unwatch', empty],
  ['ack', ack],
])

const TO_DEVICE: ReadonlyMap<string, Check> = new Map<string, Check>([
  ['hello', obj((o) => {
    o.req('protocol', int(1, 1))
    o.req('nonce', str(FORMS.nonce))
    o.req('server_time', timestamp)
    o.req('expires_in_s', int(5, 120))
    o.req('features', features)
  })],
  ['ping', empty],
  ['progress', callIdAnd((o) => { o.req('state', oneOf(PROGRESS_STATES)); o.opt('sdp', sdp) })],
  ['answered', callIdAnd((o) => o.req('sdp', sdp))],
  ['ring', callIdAnd((o) => {
    o.req('from', obj((f) => {
      f.req('number', str(FORMS.caller_number))
      f.opt('name', str(FORMS.caller_name))
    }))
    o.req('sdp', sdp)
    o.req('ice', obj(iceConfig))
  })],
  ['cancel', callIdAnd((o) => o.req('reason', oneOf(CANCEL_REASONS)))],
  ['bye', bye],
  ['reoffer', reoffer],
  ['transfer_progress', callIdAnd((o) => { o.req('status', oneOf(TRANSFER_STATES)); o.opt('sip_status', int(100, 699)) })],
  ['line', obj(lineState)],
  ['presence', obj((o) => {
    o.req('changes', list(presenceState, 0, 2000, false))
    o.opt('parked', list(parkedCall, 0, 100, false))
    o.opt('stale', bool)
  })],
  ['signed_out', obj((o) => o.req('reason', oneOf(SIGNED_OUT_REASONS)))],
  ['going_away', obj((o) => o.req('retry_after_ms', int(2000, 5000)))],
  ['ack', ack],
])

/** The message types each side receives (test/contract.test.ts compares them with the schema's to_gateway and to_device). */
export const RECEIVED: Readonly<Record<Direction, readonly string[]>> = {
  to_gateway: [...TO_GATEWAY.keys()],
  to_device: [...TO_DEVICE.keys()],
}

function guard<T>(value: unknown, table: ReadonlyMap<string, Check>, sender: string): Guarded<T> {
  const w = new Walk()
  const o = new Obj(w, value, '')
  o.req('type', anyString)
  const type = o.value['type']
  const body = typeof type === 'string' ? table.get(type) : undefined
  if (body === undefined) {
    w.fail('/type', `is not a message ${sender} sends`)
  } else {
    o.req('id', str(FORMS.id))
    o.req('ts', timestamp)
    o.req('body', body)
  }
  o.done()
  return w.failure === undefined ? { ok: true, message: value as T } : { ok: false, ...w.failure }
}

/** A parsed frame from the gateway, checked: what a device acts on. */
export function guardToDevice(value: unknown): Guarded<ToDevice> {
  return guard<ToDevice>(value, TO_DEVICE, 'the gateway')
}

/** A parsed frame from a device, checked (the test harness's fake gateway uses it). */
export function guardToGateway(value: unknown): Guarded<ToGateway> {
  return guard<ToGateway>(value, TO_GATEWAY, 'a device')
}

/** The UTF-8 length of a string, without TextEncoder (the core has no DOM). A lone surrogate counts as U+FFFD would: 3 bytes. */
export function utf8Length(s: string): number {
  let n = 0
  for (const ch of s) {
    const c = ch.codePointAt(0) as number
    n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4
  }
  return n
}

/** One text frame, parsed and checked for the side that received it. */
export function decodeFrame(text: string, direction: 'to_device'): Guarded<ToDevice>
export function decodeFrame(text: string, direction: 'to_gateway'): Guarded<ToGateway>
export function decodeFrame(text: string, direction: Direction): Guarded<ToDevice | ToGateway>
export function decodeFrame(text: string, direction: Direction): Guarded<ToDevice | ToGateway> {
  if (text.length > MAX_FRAME_BYTES || utf8Length(text) > MAX_FRAME_BYTES) {
    return { ok: false, field: '', reason: `is larger than ${MAX_FRAME_BYTES} bytes` }
  }
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch {
    return { ok: false, field: '', reason: 'is not JSON' }
  }
  return direction === 'to_device' ? guardToDevice(value) : guardToGateway(value)
}
