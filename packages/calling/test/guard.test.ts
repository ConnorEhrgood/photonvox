// The guard's own edges, beyond the contract's samples (test/contract.test.ts): frames that are not one object, sizes in UTF-8, keys that
// look like Object.prototype's, and every kind of refusal with the field and reason it gives.
import { describe, expect, it } from 'vitest'
import { MAX_FRAME_BYTES } from '../src/core/protocol/messages'
import { decodeFrame, guardToDevice, guardToGateway, utf8Length } from '../src/core/protocol/guard'
import type { Guarded } from '../src/core/protocol/guard'
import { calling } from './contract'

const sample = (name: string): Record<string, unknown> =>
  JSON.parse(JSON.stringify(calling().samples.find((s) => s.name === name)?.data)) as Record<string, unknown>
const body = (m: Record<string, unknown>): Record<string, unknown> => m['body'] as Record<string, unknown>
const refusal = (g: Guarded<unknown>): [string, string] => (g.ok ? ['accepted', ''] : [g.field, g.reason])

describe('frames', () => {
  it('counts UTF-8 bytes as TextEncoder would', () => {
    expect(utf8Length('aé€\u{1f4de}')).toBe(1 + 2 + 3 + 4)
    expect(utf8Length('\ud800')).toBe(3) // a lone surrogate becomes U+FFFD
  })

  it('refuses a frame over 65,536 bytes, counted in UTF-8', () => {
    expect(refusal(decodeFrame(' '.repeat(MAX_FRAME_BYTES + 1), 'to_device'))).toEqual(['', 'is larger than 65536 bytes'])
    expect(refusal(decodeFrame('€'.repeat(MAX_FRAME_BYTES / 2), 'to_device'))).toEqual(['', 'is larger than 65536 bytes'])
  })

  it('refuses what is not one JSON object', () => {
    expect(refusal(decodeFrame('{"id":', 'to_gateway'))).toEqual(['', 'is not JSON'])
    expect(refusal(decodeFrame('[]', 'to_gateway'))).toEqual(['', 'must be an object'])
    expect(refusal(guardToDevice(null))).toEqual(['', 'must be an object'])
    expect(refusal(guardToDevice('ping'))).toEqual(['', 'must be an object'])
  })

  it('reads a frame for the side it names', () => {
    expect(decodeFrame(JSON.stringify(sample('ping.1')), 'to_device').ok).toBe(true)
    expect(refusal(decodeFrame(JSON.stringify(sample('ping.1')), 'to_gateway'))).toEqual(['/type', 'is not a message a device sends'])
  })

  it('never mistakes a key of Object.prototype for a message type or a field', () => {
    for (const type of ['constructor', '__proto__', 'toString', 'hasOwnProperty']) {
      expect(refusal(guardToGateway({ ...sample('ice.1'), type }))).toEqual(['/type', 'is not a message a device sends'])
    }
    expect(refusal(guardToGateway({ ...sample('ice.1'), type: 7 }))).toEqual(['/type', 'must be a string'])
    const m = sample('park.1')
    const own = JSON.parse(`{"call_id": "${String(body(m)['call_id'])}", "__proto__": {"to": "202"}}`) as unknown
    expect(refusal(guardToGateway({ ...m, body: own }))).toEqual(['/body/__proto__', 'is not a field here'])
  })
})

describe('refusals name the field and say why, never quoting the value', () => {
  const cases: [string, 'to_gateway' | 'to_device', (m: Record<string, unknown>) => void, string, string][] = [
    ['line.1', 'to_device', (m) => { body(m)['name'] = '' }, '/body/name', 'must be 1 to 100 characters'],
    ['call.1', 'to_gateway', (m) => { body(m)['sdp'] = 'v=0' + 'x'.repeat(16382) }, '/body/sdp', 'must be 0 to 16384 characters'],
    ['call.1', 'to_gateway', (m) => { body(m)['to'] = 202 }, '/body/to', 'must be a string'],
    ['decline.1', 'to_gateway', (m) => { body(m)['reason'] = 1 }, '/body/reason', 'must be one of busy, decline'],
    ['dtmf.1', 'to_gateway', (m) => { body(m)['duration_ms'] = '100' }, '/body/duration_ms', 'must be a number'],
    ['dtmf.1', 'to_gateway', (m) => { body(m)['duration_ms'] = 401 }, '/body/duration_ms', 'must be 40 to 400'],
    ['ack.11', 'to_gateway', (m) => { body(m)['ok'] = 1 }, '/body/ok', 'must be true or false'],
    ['ack.11', 'to_gateway', (m) => { delete body(m)['ok'] }, '/body/ok', 'is required'],
    ['connect.1', 'to_gateway', (m) => { body(m)['resume'] = 'all' }, '/body/resume', 'must be a list'],
    ['hello.1', 'to_device', (m) => { body(m)['features'] = Array.from({ length: 33 }, (_, i) => `f${i}`) }, '/body/features', 'must hold 0 to 32 items'],
    ['hello.1', 'to_device', (m) => { body(m)['features'] = ['hold', 'hold'] }, '/body/features', 'must not repeat an item'],
    ['ack.3', 'to_device', (m) => { (body(m)['result'] as { servers: { urls: string[] }[] }).servers[0].urls = [] }, '/body/result/servers/0/urls', 'must hold 1 to 4 items'],
    ['ack.3', 'to_device', (m) => { (body(m)['result'] as { servers: unknown[] }).servers[0] = 'stun:x' }, '/body/result/servers/0', 'must be an object'],
    ['ack.6', 'to_device', (m) => { (body(m)['result'] as Record<string, unknown>)['slot'] = 5901 }, '/body/result/slot', 'must be a string'],
    ['ack.7', 'to_device', (m) => { delete (body(m)['result'] as Record<string, unknown>)['parked'] }, '/body/result/parked', 'is required'],
    ['presence.1', 'to_device', (m) => { body(m)['parked'] = [{ slot: '5901' }] }, '/body/parked/0/since', 'is required'],
    ['ice.1', 'to_gateway', (m) => { body(m)['a/b~c'] = 1 }, '/body/a~1b~0c', 'is not a field here'],
    ['ice.1', 'to_gateway', (m) => { m['body'] = null }, '/body', 'must be an object'],
    ['ice.1', 'to_gateway', (m) => { delete m['id'] }, '/id', 'is required'],
    ['ice.1', 'to_gateway', (m) => { m['ts'] = '2026-12-15 14:03:11.402Z' }, '/ts', "is not in the contract's form"],
  ]
  it.each(cases)('%s (%s) -> %s', (name, direction, change, field, reason) => {
    const m = sample(name)
    change(m)
    const g = direction === 'to_device' ? guardToDevice(m) : guardToGateway(m)
    expect(refusal(g)).toEqual([field, reason])
  })

  it('takes the first refusal only', () => {
    const m = sample('call.1')
    body(m)['to'] = 'x'
    body(m)['sdp'] = 'x'
    expect(refusal(guardToGateway(m))).toEqual(['/body/to', "is not in the contract's form"])
  })

  it('reads 40.0 as the integer 40, as JSON Schema does', () => {
    expect(decodeFrame(JSON.stringify(sample('dtmf.1')).replace('"duration_ms":100', '"duration_ms":100.0'), 'to_gateway').ok).toBe(true)
    expect(refusal(decodeFrame(JSON.stringify(sample('dtmf.1')).replace('"duration_ms":100', '"duration_ms":1e400'), 'to_gateway')))
      .toEqual(['/body/duration_ms', 'must be a whole number'])
  })

  it('returns the very object it checked', () => {
    const m = sample('ring.1')
    const g = guardToDevice(m)
    expect(g.ok && g.message).toBe(m)
  })
})
