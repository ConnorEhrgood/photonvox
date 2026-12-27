// Moving numbers in from another provider (docs/PORTING.md): from the contract's own samples (contract/transfers/samples.json), in each state a transfer can be in. All made up; the account number and
// the PIN of the shots that type one are "0000000000" and "0000", and the page covers them.
import { readFileSync } from 'node:fs'

const S = JSON.parse(readFileSync(new URL('../../../contract/transfers/samples.json', import.meta.url)))
const copy = (x) => structuredClone(x)
const day = (n, hour = 15) => { const d = new Date(Date.now() + n * 864e5); d.setUTCHours(hour, 0, 0, 0); return d.toISOString() }
const date = (n) => day(n).slice(0, 10)
const T = '/platform/transfers'
const ID = 'x1'
// 555-0100 to 555-0199 of each area code are nobody's.
const num = (n) => `+1${['724', '412', '878'][Math.floor(n / 100)]}55501${String(n % 100).padStart(2, '0')}`

const base = (o = {}) => { const t = { ...copy(S.attention), id: ID, organization: 'Example Bakery', ends_on: null, ...o }; return t }
const many = (n, state, order = 'o1') => Array.from({ length: n }, (_, i) => ({ number: num(i), state, order_id: order }))
const order = (state, o = {}) => ({ id: 'o1', state, telnyx_status: state, support_key: 'sr_1a2b3c', count: 3, confirmed: null, problems: [], ...o })
const right = S.attention.checklist.map((c) => ({ ...c, ok: true, text: c.key === 'rings' ? 'Every number is in the published phone system and rings something.' : c.text }))
const can = (o = {}) => ({ edit: true, edit_day: true, submit: true, cancel: true, why_not_submit: '', why_not_cancel: '', ...o })
const locked = { edit: false, submit: false, why_not_submit: 'It is on its way already.' }
const noDay = { wished: null, confirmed: null, change_until: null, cancel_until: null }

const STATES = {
  draft: { ...copy(S.draft), id: ID },
  filled: base({ state: 'draft', submitted_at: null, checked_at: null, numbers: many(3, 'draft'), orders: [order('draft')], comments: [], ends_on: date(28), day: { ...noDay, wished: day(12) }, can: can(),
    papers: { letter: { ...S.attention.papers.letter, signed_on: date(-2), too_old_on: date(58), uploaded_at: day(-1) }, bill: { ...S.attention.papers.bill, signed_on: date(-9), too_old_on: date(21), uploaded_at: day(-1) } } }),
  attention: base({ ends_on: date(14) }),
  waiting: base({ state: 'waiting', numbers: many(3, 'waiting'), orders: [order('waiting')], day: { ...noDay, wished: day(12) }, checklist: S.attention.checklist, comments: [], can: can(locked) }),
  confirmed: base({ state: 'confirmed', numbers: many(3, 'confirmed'), orders: [order('confirmed', { confirmed: day(12) })], day: { wished: day(12), confirmed: day(12), change_until: day(9), cancel_until: day(10) }, checklist: right, comments: [], can: can(locked) }),
  late: base({ state: 'confirmed', numbers: many(1, 'confirmed'), orders: [order('confirmed', { confirmed: day(1), count: 1 })], day: { wished: day(1), confirmed: day(1), change_until: day(-2), cancel_until: day(-1) }, checklist: right, comments: [],
    can: can({ ...locked, edit_day: false, cancel: false, why_not_cancel: S.refusals.too_late.detail }) }),
  moving: base({ state: 'moving', numbers: [...many(2, 'moving'), { number: num(7), state: 'done', order_id: 'o1' }], orders: [order('moving')], day: { ...noDay, confirmed: day(0) }, checklist: right, comments: [], can: can({ ...locked, edit_day: false, cancel: false, why_not_cancel: S.refusals.too_late.detail }) }),
  done: base({ state: 'done', numbers: many(3, 'done'), orders: [order('done', { confirmed: day(-1) })], day: { ...noDay, confirmed: day(-1) }, holder: { ...S.attention.holder, account_number: { set: false, ends_in: '' }, pin: { set: false } }, checklist: right, comments: [],
    can: can({ ...locked, edit_day: false, cancel: false }) }),
  canceled: base({ state: 'canceled', numbers: many(3, 'canceled'), orders: [order('canceled')], day: noDay, comments: [], checklist: [], can: can({ ...locked, edit_day: false, cancel: false }) }),
}
STATES.big = { ...copy(STATES.filled), organization: 'The Greater Washington County Cooperative Extension and Community Development Association of Southwestern Pennsylvania', numbers: many(200, 'draft') }
STATES.asked = { ...copy(STATES.draft), record: { ...S.draft.record, state: 'asked', asked_at: new Date(Date.now() - 4 * 60e3).toISOString() } }
STATES.odd = { ...copy(STATES.waiting), state: 'attention', orders: [order('attention', { telnyx_status: 'port-out-review' })], error: 'Telnyx is not answering right now.', can: can({ submit: false, why_not_submit: 'Ask Telnyx what is missing.' }) }

const me = (o = {}) => ({ id: 'p1', name: 'Sam Staff', email: 'sam@example.com', is_staff: true, is_platform_admin: true, features: S.me_features, tenants: [{ id: S.attention.tenant_id, name: 'Example Bakery', slug: 'example-bakery', former_slugs: [], status: 'active',
  partner_id: null, role: 'admin', scope: { all: true }, source: 'partner', expires_at: null, features: S.me_features, capabilities: ['vox.phone_system.view', 'vox.phone_system.build'] }], ...o })
const LONG = { ...S.list[1], id: 'l4', state: 'confirmed', organization: STATES.big.organization, count: 48, day: day(12), wished: day(12) }
const table = (state, o = {}) => ({ '/me': [200, me()], [T]: [200, [...S.list, LONG]], [`${T}/${ID}`]: [200, STATES[state]], [`PATCH ${T}/${ID}`]: [200, STATES[state]], [`${T}/${ID}/days`]: [200, [12, 13, 14, 15].map((n) => ({ day: date(n), from: day(n), to: day(n, 23) }))],
  [`/tenants/${S.attention.tenant_id}/sites`]: [200, [{ id: 's1', slug: 'main', name: 'Main', address: '', timezone: 'America/New_York' }]],
  '/platform/organizations': [200, [{ id: 'o1', name: 'Example Bakery', status: 'active', plan_key: '', home_region: '', partner_id: null }, { id: 'o2', name: 'Sample Dental', status: 'active', plan_key: '', home_region: '', partner_id: null }]],
  [`POST ${T}/check`]: [200, (sent) => sent.numbers.map((n) => S.check.find((c) => c.number === n) ?? { number: n, portable: true, reason: '' })], ...o })
// Somebody else changes the name while it is typed: the page reads the transfer again before it saves (React's development mode reads it twice at first).
const clash = () => { let n = 0; return table('filled', { [`${T}/${ID}`]: [200, () => (n++ > 1 ? { ...STATES.filled, holder: { ...STATES.filled.holder, name: 'Example Bakery Incorporated' } } : STATES.filled)] }) }
const P = `${T}/${ID}`
const PASTED = '(724) 555-0142\n724-555-0199, 1 800 555 0143\n555-0144'

/** `phoneSystem`: the script's own, for the customer's pages. */
export const transfersFixtures = (phoneSystem, tenant) => {
  const NEW = '+17245550160'
  const system = { ...phoneSystem, draft: { ...phoneSystem.draft, numbers: { ...phoneSystem.draft.numbers, '+17245550142': { site: 's1', open: { group: 'everyone' } } } } }
  const customer = { '/me': [200, { id: 'p1', name: 'Ada Owner', email: 'ada@example.com', is_platform_admin: false, tenants: [{ ...tenant, features: S.me_features }] }], '/tenants/t1/phone-system': [200, system],
    '/tenants/t1/numbers': [200, [NEW, '+17245550100', '+17245550142', '+14125550143'].map((number) => ({ number, carrier: 'telnyx', carrier_label: 'Telnyx', e911: null }))],
    '/tenants/t1/transfers': [200, [{ ...S.customer[0] }, { ...S.customer[1], day: day(12) }, { numbers: many(14, 'done').map((n) => n.number), state: 'done', day: day(-3) }]] }
  return [
    ['transfers-list', T, 'staff', [], {}, table('draft')],
    ['transfers-empty', T, 'staff', [], {}, table('draft', { [T]: [200, []] })],
    ['transfers-new', `${T}/new`, 'staff', [['select', 'Customer', 'o1'], ['fill', 'Numbers', PASTED], 'Check whether they can be moved', ['wait', 300]], {}, table('draft')],
    ['transfers-new-200', `${T}/new`, 'staff', [['select', 'Customer', 'o1'], ['fill', 'Numbers', many(200).map((n) => n.number).join('\n')], 'Check whether they can be moved', ['wait', 300]], {}, table('draft')],
    ['transfer-draft', P, 'staff', [['wait', 300]], {}, table('draft')],
    ['transfer-filled', P, 'staff', [['wait', 300]], {}, table('filled')],
    ['transfer-typed', P, 'staff', [['wait', 300], ['fill', /^Account number$/, '0000000000'], ['fill', /^PIN$/, '0000'], ['fill', /^ZIP code$/, '1530'], ['click', 'button', /^Save$/]], {}, table('filled')],
    ['transfer-conflict', P, 'staff', [['wait', 300], ['fill', /^Name on the account$/, 'Example Bakery, LLC'], ['click', 'button', /^Save$/], ['wait', 400]], {}, clash],
    ['transfer-asked', P, 'staff', [['wait', 300]], {}, table('asked')],
    ['transfer-paper', P, 'staff', [['wait', 300], ['files', '[data-testid=drop-letter] input', ['signed-letter.pdf']]], {}, table('draft')],
    ['transfer-attention', P, 'staff', [['wait', 300]], {}, table('attention')],
    ['transfer-odd', P, 'staff', [['wait', 300]], {}, table('odd')],
    ['transfer-waiting', P, 'staff', [['wait', 300]], {}, table('waiting')],
    ['transfer-confirmed', P, 'staff', [['wait', 300]], {}, table('confirmed')],
    ['transfer-late', P, 'staff', [['wait', 300]], {}, table('late')],
    ['transfer-moving', P, 'staff', [['wait', 300]], {}, table('moving')],
    ['transfer-done', P, 'staff', [['wait', 300]], {}, table('done')],
    ['transfer-canceled', P, 'staff', [['wait', 300]], {}, table('canceled')],
    ['transfer-big', P, 'staff', [['wait', 300]], {}, table('big')],
    ['transfer-send', P, 'staff', [['wait', 300], 'Send to the old provider'], {}, table('filled')],
    ['transfer-send-lost', P, 'staff', [['wait', 300], 'Send to the old provider', ['clicklast', 'button', 'Send 3 numbers'], ['wait', 300]], {}, table('filled', { [`POST ${P}/submit`]: [502, { detail: { code: 'carrier_unreachable', detail: 'Nothing was sent. Telnyx is not answering right now.' } }] })],
    ['transfer-cancel', P, 'staff', [['wait', 300], 'Cancel the transfer'], {}, table('attention')],
    ['transfer-not-admin', P, 'staff', [['wait', 300]], {}, table('filled', { '/me': [200, me({ is_platform_admin: false })] })],
    ['transfer-gone', P, 'staff', [['wait', 300]], {}, table('filled', { [P]: [404, { detail: 'Not found' }] })],
    ['way-numbers', '/org/cedar-works/numbers', 'owner', [['wait', 300]], {}, customer],
    ['way-number-form', '/org/cedar-works/numbers', 'owner', [['wait', 300], 'Add a number', ['select', 'Number', '+14125550143']], {}, customer],
    ['way-site', '/org/cedar-works/sites', 'owner', [['wait', 300], 'Set up Main office for phones', ['wait', 200]], {}, customer],
    ['way-user', '/org/cedar-works/users', 'owner', [['wait', 300], 'Edit Ada Front', ['wait', 300]], {}, customer],
  ]
}
