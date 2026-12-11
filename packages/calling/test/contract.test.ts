// contract/calling/v1 against the runtime guard (docs/A1-PLAN.md P1): every sample passes the guard exactly where ajv says it is valid;
// every invalid case is refused by both, and the guard names the same field the case names (ajv's errors name it too). The guard's forms,
// enums and codes are the schema's, character for character. gateway/internal/protocol and api/tests/unit hold Go and Python to the same files.
import Ajv2020 from 'ajv/dist/2020'
import type { ErrorObject, ValidateFunction } from 'ajv'
import { describe, expect, it } from 'vitest'
import {
  BYE_REASONS, CANCEL_REASONS, CLOSE, DECLINE_REASONS, ERROR_CODES, FEATURES, LINE_REASONS, MAX_CALLS, MAX_LISTED_CALLS, MAX_SDP, PLATFORMS,
  PRESENCE_STATES, PROGRESS_STATES, REOFFER_PURPOSES, RESUMED_STATES, RING_MODES, SIGNED_OUT_REASONS, SUBPROTOCOL, TRANSFER_STATES,
} from '../src/core/protocol/messages'
import { FORMS, RECEIVED, decodeFrame, guardToDevice, guardToGateway } from '../src/core/protocol/guard'
import type { Direction, Form, Guarded } from '../src/core/protocol/guard'
import { at, calling, pointer } from './contract'

const folder = calling()
const schema = folder.schemas['calling.schema.json'] as Record<string, unknown>
const ID = schema['$id'] as string
// Strict, except strictRequired: the schema tells shapes apart with `if: {required: [x]}`, where x is defined beside the `if`, not in it.
const ajv = new Ajv2020({ allErrors: true, strict: true, strictRequired: false })
ajv.addSchema(schema)
const compiled = new Map<string, ValidateFunction>()
const validator = (def?: string): ValidateFunction => {
  const ref = def === undefined ? ID : `${ID}#/$defs/${def}`
  let v = compiled.get(ref)
  if (v === undefined) {
    v = ajv.compile({ $ref: ref })
    compiled.set(ref, v)
  }
  return v
}

const DIRECTIONS: readonly Direction[] = ['to_gateway', 'to_device']
const guards: Record<Direction, (v: unknown) => Guarded<unknown>> = { to_gateway: guardToGateway, to_device: guardToDevice }

/** type -> the $def that message is, for the side receiving it. */
function defsByType(direction: Direction): Map<string, string> {
  const out = new Map<string, string>()
  for (const r of at(schema, `#/$defs/${direction}/oneOf`) as { $ref: string }[]) {
    const def = r.$ref.replace('#/$defs/', '')
    out.set(at(schema, `#/$defs/${def}/properties/type/const`) as string, def)
  }
  return out
}

/** Every field ajv's errors name: a missing or unknown property names itself, as the Go and Python tests count. */
function fields(errors: readonly ErrorObject[] | null | undefined): Set<string> {
  const out = new Set<string>()
  for (const e of errors ?? []) {
    const p = e.params as { missingProperty?: string; additionalProperty?: string }
    if (e.keyword === 'required') out.add(pointer(e.instancePath, p.missingProperty as string))
    else if (e.keyword === 'additionalProperties') out.add(pointer(e.instancePath, p.additionalProperty as string))
    else out.add(e.instancePath)
  }
  return out
}

describe('the schema', () => {
  it('compiles under ajv strict mode', () => {
    expect(validator()).toBeTypeOf('function')
  })

  it('lists for each side exactly the messages the guard reads', () => {
    for (const d of DIRECTIONS) expect([...defsByType(d).keys()].sort()).toEqual([...RECEIVED[d]].sort())
  })
})

describe('samples', () => {
  const covered = new Set<string>()
  for (const s of folder.samples) {
    it(`${s.name} passes the guard exactly where ajv accepts it`, () => {
      const msg = s.data as { type: string }
      expect(s.name.split('.')[0]).toBe(msg.type)
      expect(validator()(msg), JSON.stringify(validator().errors)).toBe(true)
      let accepted = 0
      for (const d of DIRECTIONS) {
        const valid = validator(d)(msg)
        const got = guards[d](msg)
        expect(got.ok, `${d}: ${JSON.stringify(got)}`).toBe(valid)
        if (got.ok) {
          accepted++
          covered.add(`${d} ${msg.type}`)
          expect(got.message).toBe(msg)
          expect(decodeFrame(JSON.stringify(msg), d)).toEqual(got)
        }
      }
      expect(accepted).toBeGreaterThan(0)
    })
  }

  it('cover every message each side receives', () => {
    for (const d of DIRECTIONS) for (const t of defsByType(d).keys()) expect(covered, `${d} ${t}`).toContain(`${d} ${t}`)
  })
})

describe('invalid cases', () => {
  for (const c of folder.invalid) {
    it(`${c.name} is refused, naming its field`, () => {
      const tc = c.data as { why: string; direction: Direction; field: string; message: unknown }
      expect(Object.keys(tc).sort()).toEqual(['direction', 'field', 'message', 'why'])
      expect(validator(tc.direction)(tc.message)).toBe(false)
      const type = typeof tc.message === 'object' && tc.message !== null ? (tc.message as { type?: unknown }).type : undefined
      const def = typeof type === 'string' ? defsByType(tc.direction).get(type) : undefined
      if (def === undefined) {
        expect(['', '/type']).toContain(tc.field)
      } else {
        const v = validator(def)
        expect(v(tc.message)).toBe(false)
        expect([...fields(v.errors)]).toContain(tc.field)
      }
      const got = guards[tc.direction](tc.message)
      expect(got.ok).toBe(false)
      if (!got.ok) expect(got.field).toBe(tc.field)
    })
  }
})

describe('the guard is the schema', () => {
  const body = (msg: string, field: string) => `#/$defs/${msg}/properties/body/properties/${field}`
  const forms: [string, Form][] = [
    ['#/$defs/id', FORMS.id], ['#/$defs/timestamp', FORMS.timestamp], ['#/$defs/uuid', FORMS.uuid], ['#/$defs/nonce', FORMS.nonce],
    ['#/$defs/signature', FORMS.signature], ['#/$defs/sdp', FORMS.sdp], ['#/$defs/dialed', FORMS.dialed], ['#/$defs/digits', FORMS.digits],
    ['#/$defs/slot', FORMS.slot], ['#/$defs/user_key', FORMS.user_key], ['#/$defs/extension', FORMS.extension], ['#/$defs/label', FORMS.label],
    ['#/$defs/sentence', FORMS.sentence], ['#/$defs/feature', FORMS.feature], [body('connect', 'app_version'), FORMS.app_version],
    ['#/$defs/ready/properties/session', FORMS.session], [`${body('ring', 'from')}/properties/number`, FORMS.caller_number],
    [`${body('ring', 'from')}/properties/name`, FORMS.caller_name], ['#/$defs/ice_server/properties/urls/items', FORMS.ice_url],
    ['#/$defs/ice_server/properties/username', FORMS.ice_token], ['#/$defs/ice_server/properties/credential', FORMS.ice_token],
    ['#/$defs/park_result/properties/slot', FORMS.slot],
  ]
  it.each(forms)('%s', (ptr, f) => {
    const s = at(schema, ptr) as { pattern: string; minLength?: number; maxLength?: number }
    expect(f.re.source).toBe(s.pattern)
    expect(f.re.flags).toBe('u')
    expect([f.min, f.max]).toEqual([s.minLength ?? 0, s.maxLength ?? 0])
  })

  const enums: [string, readonly string[]][] = [
    ['#/$defs/platform', PLATFORMS], ['#/$defs/ring_mode', RING_MODES], ['#/$defs/line_state/properties/state', ['ready', 'unavailable']],
    ['#/$defs/line_state/properties/reason', LINE_REASONS], [body('progress', 'state'), PROGRESS_STATES],
    [body('decline', 'reason'), DECLINE_REASONS], [body('cancel_notice', 'reason'), CANCEL_REASONS], [body('bye', 'reason'), BYE_REASONS],
    [body('reoffer', 'purpose'), REOFFER_PURPOSES], [body('transfer_progress', 'status'), TRANSFER_STATES],
    ['#/$defs/presence_state/properties/state', PRESENCE_STATES], [body('signed_out', 'reason'), SIGNED_OUT_REASONS],
    ['#/$defs/ready/properties/calls/items/properties/state', RESUMED_STATES], ['#/$defs/error_code', ERROR_CODES],
  ]
  it.each(enums)('%s', (ptr, values) => {
    expect(at(schema, `${ptr}/enum`)).toEqual(values)
  })

  it('has the close codes, the features and the limits', () => {
    expect(at(schema, '#/$defs/close_code/enum')).toEqual(Object.values(CLOSE))
    expect(at(schema, '#/$defs/feature/description')).toContain(FEATURES.join(', '))
    expect(at(schema, '#/$defs/sdp/maxLength')).toBe(MAX_SDP)
    // The lists of a device's calls hold more than the call cap: emergency calls bypass it (docs/A1-PLAN.md §10.7).
    expect(at(schema, '#/$defs/connect/properties/body/properties/resume/maxItems')).toBe(MAX_LISTED_CALLS)
    expect(at(schema, '#/$defs/ready/properties/calls/maxItems')).toBe(MAX_LISTED_CALLS)
    const most = at(schema, '#/$defs/ready/properties/limits/properties/calls/maximum') as number
    expect(MAX_CALLS).toBeLessThanOrEqual(most)
    expect(MAX_LISTED_CALLS).toBeGreaterThan(most)
    expect(SUBPROTOCOL).toBe('photonvox.calling.v1')
  })
})

// README "Caller ID": what a gateway makes of a From header's user part and display name, so a ring is never refused for its caller ID.
// A reference reproduction of the vectors (Go's protocol.NormalizeCaller is the gateway's; P7's fake gateway uses the same rule).
function normalizeCaller(number: string, name: string | null): { number: string; name?: string } {
  let kept = ''
  for (let i = 0; i < number.length; i++) {
    let c = number[i] as string
    if (c === '%' && /^[0-9A-Fa-f]{2}$/u.test(number.slice(i + 1, i + 3))) {
      c = String.fromCharCode(parseInt(number.slice(i + 1, i + 3), 16))
      i += 2
    }
    if (/^[0-9A-Za-z+*#._-]$/u.test(c)) kept += c
  }
  const out: { number: string; name?: string } = { number: kept.slice(0, 64) || 'anonymous' }
  let shown = [...(name ?? '')].map((ch) => (/^[\x00-\x1f\x7f]$/u.test(ch) ? ' ' : ch)).join('').replace(/^ +| +$/gu, '')
  if ([...shown].length > 80) shown = [...shown].slice(0, 80).join('').replace(/ +$/u, '')
  if (shown !== '') out.name = shown
  return out
}

describe('caller IDs', () => {
  const vectors = folder.vectors as { callers: { number: string; name: string | null; from: { number: string; name?: string } }[] }
  const ring = folder.samples.find((s) => s.name === 'ring.1')?.data as { body: Record<string, unknown> }

  it('has vectors', () => {
    expect(vectors.callers.length).toBeGreaterThan(0)
  })

  for (const c of vectors.callers) {
    it(`${JSON.stringify(c.number).slice(0, 24)} rings as ${JSON.stringify(c.from).slice(0, 40)}`, () => {
      expect(normalizeCaller(c.number, c.name)).toEqual(c.from)
      const msg = { ...ring, body: { ...ring.body, from: c.from } }
      expect(validator('to_device')(msg)).toBe(true)
      expect(guardToDevice(msg).ok).toBe(true)
    })
  }
})
