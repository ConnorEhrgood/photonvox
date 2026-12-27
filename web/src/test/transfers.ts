import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { NumberCheck, OfferedDay, OnTheWay, Transfer, TransferOrder, TransferRow, TransferState } from '../api/transfers'
import type { Me } from '../api/types'
import { meWith, OWNER } from './helpers'

/** The contract's own samples (contract/transfers/samples.json): the API's tests hold them to what it answers, these draw the pages from them. */
export const SAMPLES = JSON.parse(readFileSync(join(process.cwd(), '../contract/transfers/samples.json'), 'utf8')) as {
  me_features: string[]; check: NumberCheck[]; list: TransferRow[]; attention: Transfer; draft: Transfer; days: OfferedDay[]; customer: OnTheWay[]
  refusals: Record<'not_portable' | 'missing' | 'too_late', { code: string; detail: string }>
}
export const ID = SAMPLES.attention.id
export const PATH = `/platform/transfers/${ID}`
export const STAFF: Me = { ...meWith(), is_staff: true, is_platform_admin: true, features: SAMPLES.me_features }
/** Staff who also look after the customer: the checklist can lead to their pages. */
export const THEIR_STAFF: Me = { ...STAFF, tenants: [{ ...OWNER, id: SAMPLES.attention.tenant_id, slug: 'example-bakery', name: 'Example Bakery' }] }

type Over = Omit<Partial<Transfer>, 'can' | 'day'> & { can?: Partial<Transfer['can']>; day?: Partial<Transfer['day']> }
export const order = (state: TransferState, o: Partial<TransferOrder> = {}): TransferOrder => ({ id: 'o1', state, telnyx_status: state === 'attention' ? 'exception' : state, support_key: 'sr_1', count: 2, confirmed: null, problems: [], ...o })
/** One order's transfer in a state, everything filled in. */
export function transfer(state: TransferState, { can, day, ...over }: Over = {}): Transfer {
  const mine = state === 'draft' || state === 'attention'
  const over_ = state === 'done' || state === 'canceled'
  return {
    ...structuredClone(SAMPLES.attention), state, ends_on: null, missing: [], comments: [], submitted_at: state === 'draft' ? null : '2026-12-22T16:20:00+00:00',
    numbers: [{ number: '+17245550142', state, order_id: 'o1' }, { number: '+17245550143', state, order_id: 'o1' }], orders: [order(state)], ...over,
    day: { wished: '2027-01-05T15:00:00+00:00', confirmed: null, change_until: null, cancel_until: null, ...day },
    can: { edit: mine, edit_day: !over_ && state !== 'moving', submit: mine, cancel: !over_ && state !== 'moving', why_not_submit: '', why_not_cancel: '', ...can },
  }
}
export const refusal = (status: number, code: string, detail: string, more: Record<string, unknown> = {}) => new Response(JSON.stringify({ detail: { code, detail, ...more } }), { status })
