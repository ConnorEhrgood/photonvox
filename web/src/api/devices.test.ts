import { webcrypto } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { VERSION, type KeyMaker } from '@photonvox/calling'
import { webCryptoKeys } from '@photonvox/calling/web'
import { describe, expect, it } from 'vitest'
import { MAX_DEVICES_PER_LINE } from '../calling/copy'
import { browserInfo } from '../calling/deps'
import { fakeKeys } from '../calling/fakeEngine'
import { describeError } from './client'
import {
  apiError, CANCELED, CODE, CODE_CODES, CODES, DIRECTORY, ENROLL_CODES, ENROLLED, KEYS, LINE, LINE_NOT_PUBLISHED, LINE_STATES, LINK_CODES, LINKED, LINKS,
  LINKS_LINKED, MY_DEVICES, NEW_CODE, PLATFORMS, REFUSED, response, REVOKED, REVOKED_REASONS, RINGS, SIGNED_OUT, TEAM_DEVICES, UNLINKED, type Refused,
} from './fixtures'

// vox-api's device routes (A1 P2, docs/A1-PLAN.md §8.3) as the web calls them, held to the API's own source: the keys each handler writes,
// the fields each request body has, every refusal's status, code and sentence, and the values of each enumeration. src/api/fixtures.ts holds
// an answer of each route (copied from api/tests/api/test_devices.py) typed by src/api/types.ts; tsc holds those types to KEYS, and this
// test holds KEYS and the fixtures to api/app. A change on either side fails here, naming the route.

const APP = join(__dirname, '../../../api/app')        // jsdom gives import.meta.url no file: scheme
const read = (p: string): string => readFileSync(join(APP, p), 'utf8')
const routes = read('routes/devices.py')
const rules = read('devices.py')
const models = read('models.py')
const model = read('document/model.py')
const sorted = (xs: Iterable<string>): string[] => [...new Set(xs)].sort()

/** A top-level `def name(` or `class Name(` and its body: up to the next line that starts at column 0. */
function block(src: string, head: string): string {
  const at = src.indexOf(`\n${head}`)
  if (at < 0) throw new Error(`api/app: no ${head}`)
  const rest = src.slice(at + 1)
  const end = rest.slice(1).search(/\n(?=\S)/u)
  return end < 0 ? rest : rest.slice(0, end + 1)
}
/** The keys a handler writes into its answers: `"key": …` in a dict (after `{` or `,`, not a comparison's `!= "x":`), and `out["key"] = …`. */
const written = (name: string): string[] => {
  const body = block(routes, `def ${name}(`)
  return sorted([...body.matchAll(/(?<=[{,]\s*)"([a-z_]+)":/gu), ...body.matchAll(/\["([a-z_]+)"\]\s*=(?!=)/gu)].map((m) => m[1] as string))
}
/** A Pydantic model's own fields (its parent's are its parent's). */
const fields = (name: string): string[] => sorted([...block(routes, `class ${name}(`).matchAll(/^ {4}([a-z_]+):/gmu)].map((m) => m[1] as string))
/** A Literal[...]'s strings. */
const literal = (src: string, re: RegExp): string[] => sorted([...(re.exec(src)?.[1] ?? '').matchAll(/"([A-Za-z0-9_]*)"/gu)].map((m) => m[1] as string))
const keys = (o: object): string[] => Object.keys(o).sort()

describe('each answer has exactly the keys its handler writes', () => {
  it.each([
    ['my_lines', 'GET /tenants/{tid}/me/lines', ['lines', 'gateway', ...KEYS.line]],
    ['my_directory', 'GET /tenants/{tid}/me/directory', ['people', ...KEYS.directoryEntry]],
    ['enroll_device', 'POST /tenants/{tid}/me/devices', [...KEYS.enrolled, ...KEYS.enrolledLine]],
    ['my_devices', 'GET /me/devices', ['devices', ...KEYS.myDevice.filter((k) => !KEYS.device.includes(k))]],
    ['sign_out', 'DELETE /me/devices/{id}', KEYS.signedOut],
    ['_device', 'a device', KEYS.device],
    ['_ring', 'what a phone said about ringing', KEYS.ringCheck],
    ['list_devices', 'GET /tenants/{tid}/devices', ['devices', ...KEYS.teamDevice.filter((k) => !KEYS.device.includes(k))]],
    ['list_links', 'GET /tenants/{tid}/phone-system/links', [...KEYS.links, ...KEYS.linkRow, ...KEYS.link]],
    ['_person', 'a person who can be linked', KEYS.linkPerson],
    ['_link_json', 'PUT …/users/{user}/link', KEYS.linked],
    ['unlink_user', 'DELETE …/users/{user}/link', KEYS.unlinked],
    ['make_code', 'POST …/users/{user}/pairing-codes', KEYS.newPairingCode],
    ['_code_json', 'a pairing code', KEYS.pairingCode],
    ['list_codes', 'GET …/phone-system/pairing-codes', ['codes']],
  ] as const)('%s (%s)', (handler, _route, expected) => {
    expect(written(handler)).toEqual(sorted(expected))
  })

  it('the answers built from others are what they are built from', () => {
    expect(block(routes, 'def my_devices(')).toContain('{**_device(d), "tenant_id"')
    expect(block(routes, 'def list_devices(')).toContain('{**_device(d), "person_name"')
    expect(block(routes, 'def revoke_device(')).toMatch(/return _device\(d\)\s*$/u)                  // DELETE /tenants/{tid}/devices/{id}
    expect(block(routes, 'def link_user(')).toMatch(/return _link_json\(link\)\s*$/u)
    expect(block(routes, 'def cancel_code(')).toMatch(/return _code_json\(c\)\s*$/u)               // DELETE …/pairing-codes/{id}
    expect(block(routes, 'def list_links(')).toContain('_person(p)')
  })

  it('the fixtures have those keys', () => {
    expect(keys(LINE)).toEqual(sorted(KEYS.line))
    expect(keys(LINE_NOT_PUBLISHED)).toEqual(sorted(KEYS.line.filter((k) => k !== 'device_url'))) // only a ready line has device_url
    expect(keys(ENROLLED)).toEqual(sorted(KEYS.enrolled))
    expect(keys(ENROLLED.line)).toEqual(sorted(KEYS.enrolledLine))
    for (const d of MY_DEVICES.devices) expect(keys(d)).toEqual(sorted(KEYS.myDevice))
    for (const d of TEAM_DEVICES.devices) expect(keys(d)).toEqual(sorted(KEYS.teamDevice))
    expect(keys(REVOKED)).toEqual(sorted(KEYS.device))
    expect(keys(SIGNED_OUT)).toEqual(sorted(KEYS.signedOut))
    for (const p of DIRECTORY.people) expect(keys(p)).toEqual(sorted(KEYS.directoryEntry))
    for (const l of [LINKS, LINKS_LINKED]) {
      expect(keys(l)).toEqual(sorted(KEYS.links))
      for (const u of l.users) {
        expect(keys(u)).toEqual(sorted(KEYS.linkRow))
        if (u.link) expect(keys(u.link)).toEqual(sorted(KEYS.link))
        for (const p of u.suggested) expect(keys(p)).toEqual(sorted(KEYS.linkPerson))
      }
      for (const p of l.people) expect(keys(p)).toEqual(sorted(KEYS.linkPerson))
    }
    expect(keys(LINKED)).toEqual(sorted(KEYS.linked))
    expect(keys(UNLINKED)).toEqual(sorted(KEYS.unlinked))
    expect(keys(NEW_CODE)).toEqual(sorted(KEYS.newPairingCode))
    for (const c of [CODE, CANCELED, ...CODES.codes]) expect(keys(c)).toEqual(sorted(KEYS.pairingCode))
    expect(LINE.ring).toBe('everywhere')
    expect(LINE_NOT_PUBLISHED.ring).toBe('everywhere') // a user no longer published: `user.ring if user else "everywhere"`
    expect(block(routes, 'def my_lines(')).toContain('"ring": user.ring if user else "everywhere"')
  })

  it('a code is XXXX-XXXX, its link names the web app, and its hint is 2 characters', () => {
    expect(NEW_CODE.code).toMatch(/^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$/u)
    expect(NEW_CODE.payload).toBe(`http://localhost:5183/pair#${NEW_CODE.code.replace('-', '')}`)
    expect(rules).toMatch(/HINT_CHARS = 2\b/u)
    expect(CODE.hint).toHaveLength(2)
  })
})

describe('each request body has exactly the fields vox-api reads', () => {
  it('POST /me/devices: EnrollIn (DeviceIn and user_key), the proof {t, sig}', () => {
    expect(block(routes, 'class EnrollIn(')).toContain('class EnrollIn(DeviceIn)')
    // hub.test.ts: what the hub sends has these. `push` (an Android device's FCM token, A3) is the one field only the app sends, never the browser.
    expect([...fields('DeviceIn'), ...fields('EnrollIn')].sort()).toEqual(sorted([...KEYS.enrollBody, 'push']))
    expect(fields('Proof')).toEqual(sorted(KEYS.proof))
    expect(literal(routes, /platform: Literal\[([^\]]*)\]/u)).toEqual(sorted(PLATFORMS))
    expect(literal(routes, /key_alg: Literal\[([^\]]*)\]/u)).toEqual(['ES256'])
  })

  it('PUT …/users/{user}/link: LinkIn {person_id}', () => {
    expect(fields('LinkIn')).toEqual(sorted(KEYS.linkBody))
  })

  it('what a browser sends passes vox-api’s patterns: its label and model, the package’s version, a key it accepts', async () => {
    const py = (name: string): RegExp => new RegExp(new RegExp(`^${name} = r"([^"]+)"`, 'mu').exec(routes)?.[1] ?? '^$', 'u')
    const [text, version] = [py('TEXT'), py('APP_VERSION')]
    expect(block(routes, 'class DeviceIn(')).toMatch(/model: str = Field\("", max_length=80, pattern=TEXT\)[\s\S]*label: str = Field\("", max_length=80, pattern=TEXT\)/u)
    const agents = ['Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36',
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0',
      'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0', 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Version/18.1 Safari/604.1',
      'Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) Chrome/131.0 Safari/537.36', 'Mozilla/5.0 (Linux; Android 15) Chrome/131.0 Mobile Safari/537.36', 'curl/8.0']
    for (const ua of agents) {
      const { label } = browserInfo(ua)
      expect(label.length).toBeLessThanOrEqual(80)
      expect(label).toMatch(text)
    }
    expect(VERSION).toMatch(version)
    // Only the 91-byte uncompressed P-256 SPKI (devices.parse_public_key): the browser's keys, and the fake's, are that.
    const header = Uint8Array.from(atob(/^SPKI_HEADER = base64\.b64decode\("([^"]+)"\)/mu.exec(rules)?.[1] ?? ''), (c) => c.charCodeAt(0))
    const bytes = Number(/^SPKI_BYTES = (\d+)/mu.exec(rules)?.[1])
    expect([header.length, bytes]).toEqual([27, 91])
    for (const keys of [webCryptoKeys(webcrypto.subtle as SubtleCrypto), fakeKeys()] as KeyMaker<unknown>[]) {
      const spki = (await keys.signer(await keys.generate())).publicKeySpki()
      expect([spki.length, [...spki.slice(0, header.length)]]).toEqual([bytes, [...header]])
    }
  })
})

describe('the values of each enumeration', () => {
  it('line states, revoke reasons, platforms and where calls ring', () => {
    expect(sorted([...block(rules, 'LINE_RULES').matchAll(/\("([a-z_]+)", lambda/gu)].map((m) => m[1] as string))).toEqual(sorted(LINE_STATES.filter((s) => s !== 'ready')))
    expect(rules).toContain('"ready")')
    expect(literal(models, /^REVOKED_REASONS = \(([^)]*)\)/mu)).toEqual(sorted(REVOKED_REASONS.filter((r) => r !== '')))
    const check = /platform in \(([^)]*)\)/u.exec(read('../alembic/versions/0011_app_devices.py'))?.[1] ?? ''     // ck_app_device_platform
    expect(sorted([...check.matchAll(/'([a-z]+)'/gu)].map((m) => m[1] as string))).toEqual(sorted(PLATFORMS))
    expect(literal(model, /ring: Literal\[([^\]]*)\]/u)).toEqual(sorted(RINGS))
  })
})

// ---- refusals ----

/** Python's source with each f-string's constants filled in and adjacent string literals joined, so a sentence reads as it is answered. */
const constants = Object.fromEntries([...rules.matchAll(/^([A-Z_]+) = (\d+)\b/gmu)].map((m) => [`devices.${m[1]}`, m[2] as string]))
const source = [routes, read('deps.py'), read('routes/phone_system.py')].join('\n')
  .replace(/\{(devices\.[A-Z_]+)\}/gu, (_m, k: string) => constants[k] ?? `{${k}}`)
  .replace(/"\s*\n\s*f?"/gu, '')
  .replace(/\bf"/gu, '"')
const quoted = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/gu, '\\$&')

/** The status vox-api answers a `{code, detail}` with: `(status, "code", "detail")` or `HTTP_<status>_…, {"code": …, "detail": …}`. */
function statusOf(code: string, detail: string): number | undefined {
  const tuple = new RegExp(`\\((\\d{3}), "${quoted(code)}", "${quoted(detail)}"\\)`, 'u').exec(source)
  const dict = new RegExp(`HTTP_(\\d{3})_[A-Z_]+, (?:detail=)?\\{"code": "${quoted(code)}",\\s*"detail": "${quoted(detail)}"\\}`, 'u').exec(source)
  const found = tuple ?? dict
  return found ? Number(found[1]) : undefined
}

describe('every refusal the web handles, as vox-api answers it', () => {
  const coded = Object.entries(REFUSED).filter((e): e is [string, Refused & { body: { detail: { code: string; detail: string } } }] =>
    typeof e[1].body.detail === 'object' && !Array.isArray(e[1].body.detail))

  it.each(coded)('%s', (_name, r) => {
    expect(statusOf(r.body.detail.code, r.body.detail.detail), `${r.body.detail.code}: "${r.body.detail.detail}" with ${r.status} in api/app`).toBe(r.status)
  })

  it('the most devices a line may have, which the web names in its own sentence for too_many_devices, is vox-api’s', () => {
    expect(constants['devices.MAX_DEVICES_PER_LINE']).toBe(String(MAX_DEVICES_PER_LINE))
  })

  it('the plain ones: 404 "Not found", 429 "Too many attempts"', () => {
    expect(routes).toContain('HTTPException(status.HTTP_404_NOT_FOUND, "Not found")')
    expect(routes).toContain('HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts"')
    expect(REFUSED.not_found.body.detail).toBe('Not found')
    expect(REFUSED.too_many.body.detail).toBe('Too many attempts')
  })

  it('every enrollment refusal is one of EnrollRefusal, and each has a fixture', () => {
    const shown = sorted([...block(routes, 'REFUSALS').matchAll(/"[a-z_]+": \(\d{3}, "([a-z_]+)"/gu)].map((m) => m[1] as string))
    expect(shown).toEqual(sorted(ENROLL_CODES))
    const fixtures = new Set(coded.map(([, r]) => r.body.detail.code))
    for (const c of [...ENROLL_CODES, ...CODE_CODES, ...LINK_CODES]) expect(fixtures.has(c), c).toBe(true)
  })

  it('every other code these routes answer is a link’s or a pairing code’s (or pairing’s and a phone’s own, which the web never calls)', () => {
    const others = sorted([...routes.matchAll(/_refuse\(\d{3}, "([a-z_]+)"/gu)].map((m) => m[1] as string))
    expect(others).toEqual(sorted(['not_published', 'not_a_member', 'too_many_codes', 'try_again', 'invalid_code', 'bad_report', 'too_large']))
    for (const c of others.filter((x) => !['invalid_code', 'bad_report', 'too_large'].includes(x))) expect([...LINK_CODES, ...CODE_CODES]).toContain(c)
  })

  it('the Api client gives each as its sentence and code', async () => {
    for (const [, r] of coded) {
      const e = apiError(r)
      expect([e.status, e.message, e.data?.code]).toEqual([r.status, r.body.detail.detail, r.body.detail.code])
      expect(await response(r).json()).toEqual(r.body)
    }
    expect([apiError(REFUSED.too_many).message, apiError(REFUSED.too_many).data]).toEqual(['Too many attempts', null])
    const [unreadable] = REFUSED.unreadable.body.detail as { msg: string }[]
    expect(rules).toContain(`raise ValueError("${unreadable.msg.replace('Value error, ', '')}")`)     // devices.parse_public_key
    expect(describeError(422, REFUSED.unreadable.body)).toBe(unreadable.msg.replace('Value error, ', ''))
    expect(apiError(REFUSED.unreadable).data).toBeNull()
  })
})
