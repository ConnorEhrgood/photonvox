// The contract files, as vitest.config.ts reads them (`provide`): the tests are type-checked without Node, so they do not read files.
import type { ErrorObject } from 'ajv'
import { inject } from 'vitest'

export interface ContractFile { readonly name: string; readonly data: unknown }

export interface ContractFolder {
  readonly schemas: Readonly<Record<string, Record<string, unknown>>>
  readonly samples: readonly ContractFile[]
  readonly invalid: readonly ContractFile[]
  /** contract/gateway/v1/semantic: requests every schema accepts, answered by the rules across fields (empty for calling/v1). */
  readonly semantic: readonly ContractFile[]
  readonly vectors: unknown
}

declare module 'vitest' {
  export interface ProvidedContext {
    contract: { calling: ContractFolder; gateway: ContractFolder }
    /** api/app/document/model.py and validate.py, as text (test/route.test.ts reads the extensions vox-api accepts). */
    api: { model: string; validate: string }
    /** vitest.testbed.ts: where vox-gateway-testbed listens, or why it is not running. */
    testbed: { url: string; answer: string; refuse?: string; extension?: string; colleagues?: string[]; deviceId: string } | { skip: string }
  }
}

export const calling = (): ContractFolder => inject('contract').calling
export const gateway = (): ContractFolder => inject('contract').gateway

/** A JSON pointer ("#/$defs/x/properties/y") into a schema. */
export function at(doc: unknown, ptr: string): unknown {
  let v = doc
  for (const part of ptr.replace(/^#\//u, '').split('/')) {
    if (typeof v !== 'object' || v === null || !Object.hasOwn(v, part)) throw new Error(`${ptr}: no ${part}`)
    v = (v as Record<string, unknown>)[part]
  }
  return v
}

/** A JSON pointer for a key under a path, escaped as RFC 6901 says. */
export const pointer = (base: string, key: string | number): string => `${base}/${String(key).replaceAll('~', '~0').replaceAll('/', '~1')}`

/** Every field ajv's errors name: a missing or unknown property names itself, as the Go and Python tests count. */
export function ajvFields(errors: readonly ErrorObject[] | null | undefined): Set<string> {
  const out = new Set<string>()
  for (const e of errors ?? []) {
    const p = e.params as { missingProperty?: string; additionalProperty?: string }
    if (e.keyword === 'required') out.add(pointer(e.instancePath, p.missingProperty as string))
    else if (e.keyword === 'additionalProperties') out.add(pointer(e.instancePath, p.additionalProperty as string))
    else out.add(e.instancePath)
  }
  return out
}
