// contract/gateway/v1 with ajv (docs/A1-PLAN.md P1): the third validator, beside Python's jsonschema and Go's santhosh-tekuri. Every sample
// is valid under the schema (and $def) its file name gives, every invalid case is refused naming its field, and every semantic case passes
// the schemas, so only the rules across fields (README "Rules across fields") decide it. No device reads these schemas: vox-api writes them
// and vox-gateway reads them; this holds the contract to one reading more.
import Ajv2020 from 'ajv/dist/2020'
import type { ValidateFunction } from 'ajv'
import { describe, expect, it } from 'vitest'
import { ajvFields, gateway } from './contract'

const folder = gateway()
const BASE = 'https://vox.photonind.com/contract/gateway/v1/'
// Strict, except strictRequired, as for the calling contract: `if: {required: [x]}` names x beside the `if`, not in it.
const ajv = new Ajv2020({ allErrors: true, strict: true, strictRequired: false })
for (const s of Object.values(folder.schemas)) ajv.addSchema(s)
const compiled = new Map<string, ValidateFunction>()
const validator = (file: string, def?: string): ValidateFunction => {
  const ref = def === undefined ? `${BASE}${file}` : `${BASE}${file}#/$defs/${def}`
  let v = compiled.get(ref)
  if (v === undefined) {
    v = ajv.compile({ $ref: ref })
    compiled.set(ref, v)
  }
  return v
}

/** samples/<schema>[.<def>].<n> -> the schema file and the $def. */
function where(name: string): [string, string | undefined] {
  const parts = name.split('.')
  return [`${parts[0] as string}.schema.json`, parts.length === 3 ? parts[1] : undefined]
}

describe('the gateway schemas', () => {
  it('are the three, each with its $id', () => {
    expect(Object.keys(folder.schemas).sort()).toEqual(['envelope.schema.json', 'registry.schema.json', 'status.schema.json'])
    for (const [file, s] of Object.entries(folder.schemas)) expect(s['$id']).toBe(`${BASE}${file}`)
  })
})

describe('gateway samples', () => {
  for (const s of folder.samples) {
    it(`${s.name} is valid`, () => {
      const v = validator(...where(s.name))
      expect(v(s.data), JSON.stringify(v.errors)).toBe(true)
    })
  }
})

describe('gateway invalid cases', () => {
  for (const c of folder.invalid) {
    it(`${c.name} is refused, naming its field`, () => {
      const tc = c.data as { why: string; schema: string; def?: string; field: string; document: unknown }
      expect(Object.keys(tc).every((k) => ['why', 'schema', 'def', 'field', 'document'].includes(k))).toBe(true)
      const v = validator(tc.schema, tc.def)
      expect(v(tc.document)).toBe(false)
      expect([...ajvFields(v.errors)]).toContain(tc.field)
    })
  }
})

describe('gateway semantic cases', () => {
  interface Held { revision: number; devices?: string[]; deleted?: true }
  interface Case {
    held?: Record<string, Held>
    request: { method: 'PUT' | 'DELETE'; domain: string; instance_id: string; revision: number; snapshot?: unknown }
    status: number
    answer?: Record<string, number>
  }

  it('exist', () => {
    expect(folder.semantic.length).toBeGreaterThan(0)
  })

  for (const c of folder.semantic) {
    it(`${c.name} passes every schema, so only a rule across fields decides it`, () => {
      const tc = c.data as Case
      const body = { instance_id: tc.request.instance_id, revision: tc.request.revision }
      if (tc.request.method === 'PUT') {
        expect(validator('registry.schema.json')(tc.request.snapshot)).toBe(true)
        expect(validator('envelope.schema.json')({ ...body, sealed: 'A'.repeat(38) })).toBe(true)
      } else {
        expect(tc.request.snapshot).toBeUndefined()
        expect(validator('envelope.schema.json', 'delete_body')(body)).toBe(true)
      }
      for (const [domain, h] of Object.entries(tc.held ?? {})) {
        expect(validator('envelope.schema.json', 'registry_answer')({ domains: { [domain]: h.revision } })).toBe(true)
      }
      if (tc.answer !== undefined) {
        expect(validator('envelope.schema.json', tc.status === 200 ? 'put_answer' : 'conflict_answer')(tc.answer)).toBe(true)
      }
    })
  }
})
