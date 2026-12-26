// The buttons on desk phones (docs/PHONE-BUTTONS.md): an organization with a few phones in different states. Every name and number is invented; the phones' shapes are the API's own
// (contract/phone-buttons/shapes.json).
import { readFileSync } from 'node:fs'

const SHAPES = JSON.parse(readFileSync(new URL('../../../contract/phone-buttons/shapes.json', import.meta.url), 'utf8'))
const used = (models) => [...models.map((m) => ({ ...SHAPES.find((s) => s.model === m), used: true })), ...SHAPES.filter((s) => !models.includes(s.model)).map((s) => ({ ...s, used: false }))]
const person = (key, name, extension, o = {}) => ({ key, name, extension, site_id: 's1', live: true, private: false, own: 0, refused: '', ...o })
export const PEOPLE = [
  person('u-ada', 'Ada Front', '100'), person('u-ben', 'Ben Office', '101'), person('u-dana', 'Dana Reyes', '104', { own: 4 }), person('u-ida', 'Ida Novak', '107', { private: true }), person('u-jo', 'Jo Lindqvist', '106'),
  person('u-marcus', 'Marcus Hale', '103', { own: 2 }), person('u-pat', 'Pat Pastor', '102'), person('u-sam', 'Sam Okafor', '201', { site_id: 's2' }), person('u-tess', 'Tess Warren', '202', { site_id: 's2' }),
]
const GROUPS = [{ key: 'all', name: 'Everybody', extension: '700', live: true }, { key: 'shop', name: 'Workshop', extension: '701', live: true }]
const at = '2026-12-23T15:20:00Z'
const ORG = { 2: { kind: 'watch', person: 'u-ada' }, 3: { kind: 'park', slot: 1 }, 4: { kind: 'park', slot: 2 }, 5: { kind: 'page', group: 'all' }, 6: { kind: 'voicemail' } }
const DANA = { 7: { kind: 'watch', person: 'u-ben' }, 8: { kind: 'watch', person: 'u-marcus' }, 9: { kind: 'dial', number: '+17245550188', label: 'Supplier' }, 4: { kind: 'none' } }
const BOSS = { ...Object.fromEntries(['u-ben', 'u-dana', 'u-jo', 'u-marcus', 'u-pat', 'u-sam', 'u-tess'].map((p, i) => [7 + i, { kind: 'watch', person: p }])), 'm1.1': { kind: 'dial', number: '+17245550188', label: 'Supplier' },
  'm1.2': { kind: 'dial', number: '+17245550142', label: 'Landlord' }, 'm1.3': { kind: 'park', slot: 3 }, 'm1.11': { kind: 'transfer', person: 'u-ada' } }
const layer = (scope, ref, buttons, number = 1) => ({ scope, ref, number, buttons, at, by: 'Ada Owner' })
const LAYOUTS = [layer('org', '', ORG, 3), layer('site', 's2', { 2: { kind: 'watch', person: 'u-sam' }, 5: { kind: 'page', group: 'shop' } })]
const overview = (o = {}) => ({ layouts: LAYOUTS, sites: [{ id: 's1', name: 'Main office', can_edit: true }, { id: 's2', name: 'Annex', can_edit: true }], people: PEOPLE, groups: GROUPS, elsewhere: {},
  shapes: used(['GRP2612', 'GRP2602', 'GRP2650']), can: { pickup: false, intercom: false, taken_over: false, parks: 99, label: 32 }, can_edit_all: true, own_buttons: false, ...o })
const phone = (id, key, model, o = {}) => { const p = PEOPLE.find((x) => x.key === key); return { id, mac: 'EC:74:D7:00:00:0' + id.at(-1), model, site_id: p.site_id, online: true, user: { key, name: p.name, extension: p.extension }, refused: null, digest: 'd' + id,
  state: 'done', why: '', words: 'On the phone.', known: true, differs: false, at, by: 'Ada Owner', offer: true, can_put: true, problems: [], ...o } }
const unknown = { state: '', words: 'PhotonVox doesn’t know what is on this phone’s buttons.', known: false, differs: true, at: null, by: '' }
const PHONES = [
  phone('p1', 'u-ada', 'GRP2612'), phone('p2', 'u-dana', 'GRP2612', { differs: true }), phone('p3', 'u-ben', 'GRP2602', unknown),
  phone('p4', 'u-marcus', 'GRP2602', { state: 'waiting', why: 'offline', words: 'Waiting: the phone is offline. It gets them when it is back.', online: false }),
  phone('p5', 'u-pat', 'GRP2650', { state: 'waiting', why: 'on_call', words: 'Waiting: the phone is on a call. It gets them when the call is over.' }),
  phone('p6', 'u-sam', 'GRP2612', { state: 'sent', words: 'Sent. Waiting until the phone has them.' }),
  phone('p7', 'u-tess', 'GRP2602', { ...unknown, refused: { code: 'adopted', detail: 'This phone was set up before PhotonVox took over. Photon needs to take it over once before it can be changed here. Ask Photon.' }, offer: false }),
]
const name = (b) => b.label ?? (b.person ? PEOPLE.find((p) => p.key === b.person).name : b.group ? GROUPS.find((g) => g.key === b.group).name : b.kind === 'park' ? `Park ${b.slot}` : b.kind === 'voicemail' ? 'Voicemail' : '')
const keysFor = (model, layout) => Array.from({ length: SHAPES.find((s) => s.model === model).main.left * 4 + SHAPES.find((s) => s.model === model).main.right * 4 }, (_, i) => {
  const b = layout[i + 1] ?? { kind: i ? 'none' : 'line' }
  return { place: `${i + 1}`, area: 'main', module: 0, n: i + 1, kind: b.kind, value: b.kind === 'park' ? `590${b.slot}` : '1', label: name(b), scope: 'org' }
})
const T = '/tenants/t1/buttons'
const table = (o = {}) => ({
  '/me': [200, { id: 'p1', name: 'Ada Owner', email: 'ada@example.com', is_platform_admin: false, tenants: [{ id: 't1', name: 'Cedar Works', slug: 'cedar-works', former_slugs: [], status: 'active', partner_id: null, role: 'owner', scope: { all: true },
    source: 'direct', expires_at: null, features: ['phone_buttons'], capabilities: ['vox.phone_system.view', 'vox.phone_system.build', 'vox.phone.enroll', 'vox.phone.control', 'vox.number.manage', 'vox.members.view', 'vox.self.manage'] }] }],
  [T]: [200, overview()], [`${T}/phones`]: [200, PHONES],
  [`${T}/layouts/person?ref=u-dana`]: [200, { ...layer('person', 'u-dana', DANA, 2), elsewhere: {}, versions: [{ ...layer('person', 'u-dana', DANA, 2), note: '' }, { ...layer('person', 'u-dana', { 7: { kind: 'voicemail' } }, 1), note: 'Copied from Marcus Hale' }] }],
  [`${T}/layouts/person?ref=u-pat`]: [200, { ...layer('person', 'u-pat', BOSS, 1), elsewhere: {}, versions: [] }],
  [`${T}/layouts/person?ref=u-ben`]: [200, { ...layer('person', 'u-ben', {}, 0), elsewhere: {}, versions: [] }],
  [`${T}/phones/p2`]: [200, { ...PHONES[1], shape: SHAPES.find((s) => s.model === 'GRP2612'), keys: keysFor('GRP2612', { ...ORG, ...DANA }) }],
  ...o,
})
const MINE = { allowed: true, people: PEOPLE, groups: GROUPS, shapes: used(['GRP2612']), can: overview().can, lines: [{ person: 'u-ben', name: 'Ben Office', extension: '101', site_id: 's1', number: 1, at, by: 'Ben Office',
  buttons: { 7: { kind: 'dial', number: '+17245550177', label: 'Home' } }, above: [layer('org', '', ORG)], elsewhere: {}, phones: [phone('p3', 'u-ben', 'GRP2612', { differs: true })] }] }
const P = '/org/cedar-works/phones/buttons'

export const buttonsFixtures = () => [
  ['buttons-everybody', P, 'owner', [['click', 'button', /^Button 3:/]], {}, table()],
  ['buttons-person', `${P}?for=person&ref=u-dana`, 'owner', [['click', 'button', 'Page 2'], ['click', 'button', /^Button 7:/], ['wait', 200]], {}, table()],
  ['buttons-changed', `${P}?for=person&ref=u-dana`, 'owner', [['click', 'button', /^Button 2:/], ['select', /^What it does/, 'dial'], ['click', 'radio', 'A number outside'], ['fill', /^Number/, '724 555 0123'], ['key', 'Tab'], ['fill', /^Label on the phone/, 'Delivery']], {}, table()],
  ['buttons-911', `${P}?for=person&ref=u-dana`, 'owner', [['click', 'button', /^Button 2:/], ['select', /^What it does/, 'dial'], ['click', 'radio', 'A number outside'], ['fill', /^Number/, '911']], {}, table()],
  ['buttons-name', `${P}?for=person&ref=u-dana`, 'owner', [['click', 'button', /^Button 2:/], ['select', /^What it does/, 'watch'], ['click', 'combobox', 'Colleague'], ['type', 'o']], {}, table()],
  ['buttons-small-phone', `${P}?for=model&ref=GRP2602`, 'owner', [['click', 'button', /^Button 2:/]], {}, table()],
  ['buttons-side-module', `${P}?for=person&ref=u-pat`, 'owner', [['click', 'button', /^Side module 1, button 1:/]], {}, table()],
  ['buttons-put-on', P, 'owner', [['click', 'checkbox', /^Put the buttons on Dana/], ['click', 'checkbox', /^Replace the buttons on Ben/], 'Put on 2 phones'], {}, table()],
  ['buttons-preview', P, 'owner', [['click', 'button', /^Preview for Dana/], ['wait', 400]], {}, table()],
  ['buttons-copy', `${P}?for=person&ref=u-dana`, 'owner', ['Copy to other people…'], {}, table()],
  ['my-buttons', '/org/cedar-works/my-phone', 'user', [['wait', 400]], {}, { ...table(), '/tenants/t1/me/buttons': [200, MINE] }],
]
