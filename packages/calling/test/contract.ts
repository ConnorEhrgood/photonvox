// The contract files, as vitest.config.ts reads them (`provide`): the tests are type-checked without Node, so they do not read files.
import { inject } from 'vitest'

export interface ContractFile { readonly name: string; readonly data: unknown }

export interface ContractFolder {
  readonly schemas: Readonly<Record<string, Record<string, unknown>>>
  readonly samples: readonly ContractFile[]
  readonly invalid: readonly ContractFile[]
  readonly vectors: unknown
}

declare module 'vitest' {
  export interface ProvidedContext {
    contract: { calling: ContractFolder; gateway: ContractFolder }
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
