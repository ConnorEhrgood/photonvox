// vox-api's device routes as they answer (api/app/routes/devices.py, A1 P2): one answer of each, copied from the API's own tests
// (api/tests/api/test_devices.py, its world: Cedar Works, Ada Front at 100 and Ben Office at 101 in the main office, Cy Annex at 130 in the
// annex, a gateway at wss://10.10.0.60:8443), and each refusal with its status and sentence. The tests' fakes are made from these, and
// src/api/devices.test.ts holds them and the types of src/api/types.ts to the handlers' own source. Test data only: the app never imports it.

import { errorOf, type ApiError } from './client'
import type {
  AppDevice, CodeRefusal, DevicePlatform, DirectoryEntry, EnrollBody, Enrolled, EnrollRefusal, Line, LineState, LinkBody, LinkPerson, LinkRefusal, LinkRow,
  Linked, Links, MyDevice, NewPairingCode, PairingCode, Ring, RingCheck, SignedOut, TeamDevice, Unlinked,
} from './types'

// ---- each type's keys, listed exactly (tsc refuses a list that leaves one out or names one the type does not have) ----

type Missing<T, K extends readonly PropertyKey[]> = Exclude<keyof T, K[number]>
/** `keysOf<T>()(…keys)`: every key of T, no more and no fewer. */
export const keysOf = <T>() => <const K extends readonly (keyof T & string)[]>(
  ...keys: K & ([Missing<T, K>] extends [never] ? unknown : { missing: Missing<T, K> })
): readonly string[] => keys

const DEVICE = keysOf<AppDevice>()('id', 'user', 'site_id', 'person_id', 'enrolled_via', 'platform', 'model', 'app_version', 'label', 'key_hint',
  'wake', 'unwakeable_at', 'ring', 'push_updated_at', 'created_at', 'last_seen_at', 'state', 'revoked_at', 'revoked_reason')

/** The keys of each answer's objects, as the handlers write them. */
export const KEYS = {
  line: keysOf<Line>()('phone_system_id', 'user', 'extension', 'name', 'site_id', 'ring', 'state', 'device_url'),
  enrolled: keysOf<Enrolled>()('device_id', 'gateway_url', 'line'),
  enrolledLine: keysOf<Enrolled['line']>()('user', 'extension', 'name'),
  device: DEVICE,
  ringCheck: keysOf<RingCheck>()('problems', 'checked_at'),
  myDevice: [...DEVICE, ...keysOf<Omit<MyDevice, keyof AppDevice>>()('tenant_id', 'organization')],
  teamDevice: [...DEVICE, ...keysOf<Omit<TeamDevice, keyof AppDevice>>()('person_name')],
  signedOut: keysOf<SignedOut>()('revoked_at'),
  directoryEntry: keysOf<DirectoryEntry>()('user', 'name', 'extension', 'site_name'),
  links: keysOf<Links>()('users', 'people'),
  linkRow: keysOf<LinkRow>()('user', 'name', 'extension', 'site_id', 'email', 'link', 'suggested'),
  link: keysOf<NonNullable<LinkRow['link']>>()('person_id', 'name', 'email', 'linked_by', 'linked_at'),
  linkPerson: keysOf<LinkPerson>()('person_id', 'name', 'email'),
  linked: keysOf<Linked>()('user', 'person_id', 'linked_by', 'linked_at'),
  unlinked: keysOf<Unlinked>()('user', 'devices_signed_out'),
  pairingCode: keysOf<PairingCode>()('id', 'user', 'hint', 'created_by', 'created_at', 'expires_at', 'used_at', 'canceled_at'),
  newPairingCode: keysOf<NewPairingCode>()('id', 'code', 'payload', 'app_link', 'expires_at', 'expires_in'),
  // the request bodies
  enrollBody: keysOf<EnrollBody>()('user_key', 'public_key', 'key_alg', 'platform', 'model', 'app_version', 'label', 'proof', 'emergency_notice'),
  proof: keysOf<EnrollBody['proof']>()('t', 'sig'),
  linkBody: keysOf<LinkBody>()('person_id'),
} as const

type Left<U, K extends readonly unknown[]> = Exclude<U, K[number]>
/** `every<U>()(…values)`: every member of the union U, no more and no fewer. */
export const every = <U extends string>() => <const K extends readonly U[]>(
  ...values: K & ([Left<U, K>] extends [never] ? unknown : { missing: Left<U, K> })
): readonly U[] => values

/** Every line state (app/devices.py LINE_RULES, then `ready`). */
export const LINE_STATES = every<LineState>()('ready', 'not_published', 'adopted', 'no_credential', 'no_gateway')
/** Every `revoked_reason` (api/app/models.py REVOKED_REASONS, with '' while active). */
export const REVOKED_REASONS = every<AppDevice['revoked_reason']>()('', 'signed_out', 'revoked', 'user_removed', 'person_removed', 'access_removed',
  'link_removed', 'org_removed', 'idle')
/** Every platform (routes/devices.py DeviceIn). */
export const PLATFORMS = every<DevicePlatform>()('browser', 'desktop', 'ios', 'android')
/** Where calls ring (app/document/model.py User.ring), as a line says it. */
export const RINGS = every<Ring>()('everywhere', 'app', 'desk')

// ---- the answers ----

const PS = '0d3c6f0e-5a1b-4c2d-8e9f-00000000a001'
const MAIN = '0d3c6f0e-5a1b-4c2d-8e9f-0000000051a1'
const ANNEX = '0d3c6f0e-5a1b-4c2d-8e9f-0000000051a2'
const T_A = '0d3c6f0e-5a1b-4c2d-8e9f-00000000000a'
const A_USER = '0d3c6f0e-5a1b-4c2d-8e9f-0000000000a5'
const A_OWNER = '0d3c6f0e-5a1b-4c2d-8e9f-0000000000a1'
const DEVICE_ID = '0d3c6f0e-5a1b-4c2d-8e9f-0000000d0001'
const OTHER_ID = '0d3c6f0e-5a1b-4c2d-8e9f-0000000d0002'
const PAIRED_ID = '0d3c6f0e-5a1b-4c2d-8e9f-0000000d0003'
const CODE_ID = '0d3c6f0e-5a1b-4c2d-8e9f-0000000c0001'
/** test_devices.py GATEWAY["device_url"]. */
export const GATEWAY_URL = 'wss://10.10.0.60:8443/v1/device'

/** GET /tenants/{tid}/me/lines once Ada Front is linked to a-user (test_a_linked_person_sees_their_line_enrolls_a_device_and_sees_it). */
export const LINE: Line = {
  phone_system_id: PS, user: 'u-ada-front', extension: '100', name: 'Ada Front', site_id: MAIN, ring: 'everywhere', state: 'ready', device_url: GATEWAY_URL,
}
/** The same line once its user left the published version (test_each_enrollment_refusal_has_its_code): no device_url. */
export const LINE_NOT_PUBLISHED: Line = {
  phone_system_id: PS, user: 'u-ada-front', extension: null, name: null, site_id: null, ring: 'everywhere', state: 'not_published',
}

/** POST /tenants/{tid}/me/devices → 201. */
export const ENROLLED: Enrolled = { device_id: DEVICE_ID, gateway_url: GATEWAY_URL, line: { user: 'u-ada-front', extension: '100', name: 'Ada Front' } }

const device = (o: Partial<AppDevice> = {}): AppDevice => ({
  id: DEVICE_ID, user: 'u-ada-front', site_id: MAIN, person_id: A_USER, enrolled_via: 'photonid', platform: 'browser', model: 'Chrome on macOS',
  app_version: '1.4.0', label: 'Work laptop', key_hint: '3f9a0c1b', wake: 'none', unwakeable_at: null, ring: null, push_updated_at: null, created_at: '2026-12-11T15:20:00.123456+00:00', last_seen_at: null,
  state: 'active', revoked_at: null, revoked_reason: '', ...o,
})
/** A device signed out by its person (test_a_person_signs_out_only_their_own_devices_from_anywhere). */
const SIGNED_OUT_AT = '2026-12-11T16:02:11.654321+00:00'

/** GET /me/devices: an active device, and one signed out after the person's access there ended (its organization no longer shown). */
export const MY_DEVICES: { devices: MyDevice[] } = {
  devices: [
    { ...device(), tenant_id: T_A, organization: 'Cedar Works' },
    { ...device({ id: OTHER_ID, state: 'signed_out', revoked_at: SIGNED_OUT_AT, revoked_reason: 'signed_out' }), tenant_id: T_A, organization: null },
  ],
}
/** DELETE /me/devices/{id} → 200 (the same again for a device already signed out). */
export const SIGNED_OUT: SignedOut = { revoked_at: SIGNED_OUT_AT }

/** GET /tenants/{tid}/devices: a device enrolled with PhotonID, and one paired with a code (no person; test_an_admin_makes_a_code_…). */
export const TEAM_DEVICES: { devices: TeamDevice[] } = {
  devices: [
    { ...device(), person_name: 'A User' },
    { ...device({ id: PAIRED_ID, person_id: null, enrolled_via: 'pairing', label: '', model: '' }), person_name: null },
  ],
}
/** DELETE /tenants/{tid}/devices/{id} → 200: the device alone (test_admins_list_and_sign_out_devices_at_their_sites). */
export const REVOKED: AppDevice = device({ state: 'signed_out', revoked_at: SIGNED_OUT_AT, revoked_reason: 'revoked' })

/** GET /tenants/{tid}/me/directory for a-user (test_the_directory_lists_published_people_at_reached_sites_without_emails). */
export const DIRECTORY: { people: DirectoryEntry[] } = {
  people: [
    { user: 'u-ada-front', name: 'Ada Front', extension: '100', site_name: 'Main office' },
    { user: 'u-ben-office', name: 'Ben Office', extension: '101', site_name: 'Main office' },
    { user: 'u-cy', name: 'Cy Annex', extension: '130', site_name: 'Annex' },
  ],
}

const person = (person_id: string, name: string, email: string): LinkPerson => ({ person_id, name, email })
const pid = (n: string) => `0d3c6f0e-5a1b-4c2d-8e9f-0000000000${n}`
const LINKED_AT = '2026-12-11T15:10:00.000001+00:00'
/** GET /tenants/{tid}/phone-system/links before anyone is linked (test_links_with_suggestions_and_the_people_who_can_be_linked): Ada Front's
 *  email matches a-user's (a suggestion), Ben Office and Cy Annex have none; the people who can be linked, never partner staff. */
export const LINKS: Links = {
  users: [
    { user: 'u-ada-front', name: 'Ada Front', extension: '100', site_id: MAIN, email: 'A-User@example.com', link: null,
      suggested: [person(A_USER, 'A User', 'a-user@example.com')] },
    { user: 'u-ben-office', name: 'Ben Office', extension: '101', site_id: MAIN, email: null, link: null, suggested: [] },
    { user: 'u-cy', name: 'Cy Annex', extension: '130', site_id: ANNEX, email: null, link: null, suggested: [] },
  ],
  people: [person(pid('a2'), 'A Admin', 'a-admin@example.com'), person(pid('a3'), 'A Admin S1', 'a-admin-s1@example.com'),
    person(A_OWNER, 'A Owner', 'a-owner@example.com'), person(A_USER, 'A User', 'a-user@example.com'), person(pid('a6'), 'A User S2', 'a-user-s2@example.com')],
}
/** The same once a-admin linked Ada Front to a-user: the link, and no suggestion. */
export const LINKS_LINKED: Links = {
  ...LINKS,
  users: [{ ...LINKS.users[0], link: { person_id: A_USER, name: 'A User', email: 'a-user@example.com', linked_by: 'A Admin', linked_at: LINKED_AT }, suggested: [] },
    ...LINKS.users.slice(1)],
}
/** PUT …/phone-system/users/u-ada-front/link → 200. */
export const LINKED: Linked = { user: 'u-ada-front', person_id: A_USER, linked_by: 'A Admin', linked_at: LINKED_AT }
/** DELETE …/phone-system/users/u-ada-front/link → 200 (test_moving_or_ending_a_link_signs_the_lines_devices_out). */
export const UNLINKED: Unlinked = { user: 'u-ada-front', devices_signed_out: 1 }

/** POST …/phone-system/users/u-ada-front/pairing-codes → 201 (test_an_admin_makes_a_code_…: the dev stack's web origin). */
export const NEW_CODE: NewPairingCode = {
  id: CODE_ID, code: 'K7MP-Q2XR', payload: 'http://localhost:5183/pair#K7MPQ2XR', expires_at: '2026-12-11T15:35:00.000002+00:00', expires_in: 899,
  // api/tests/api/test_devices.py (the app link of the same code, the test client's own origin, the line's gateway)
  app_link: 'photonvox://pair?c=K7MPQ2XR&a=http%3A%2F%2Ftestserver&g=wss%3A%2F%2F10.10.0.60%3A8443%2Fv1%2Fdevice',
}
/** GET …/phone-system/pairing-codes: that code waiting; its hint is 2 characters. */
export const CODE: PairingCode = { id: CODE_ID, user: 'u-ada-front', hint: 'K7', created_by: 'A Admin', created_at: '2026-12-11T15:20:00.000002+00:00',
  expires_at: '2026-12-11T15:35:00.000002+00:00', used_at: null, canceled_at: null }
export const CODES: { codes: PairingCode[] } = { codes: [CODE] }
/** DELETE …/phone-system/pairing-codes/{id} → 200: the code as it is then (test_canceling_codes_and_who_sees_them). */
export const CANCELED: PairingCode = { ...CODE, canceled_at: '2026-12-11T15:25:00.000003+00:00' }

// ---- refusals ----

/** An answer that is not 2xx: its status and FastAPI's body. */
export interface Refused { status: number; body: { detail: unknown } }
const refused = (status: number, code: string, detail: string): Refused => ({ status, body: { detail: { code, detail } } })

/** Each refusal of the routes the web calls, with vox-api's own sentence (routes/devices.py REFUSALS and its `_refuse` calls; deps.py for a
 *  suspended organization's writes, routes/phone_system.py for no phone system). */
export const REFUSED = {
  /** deps.tenant_ctx: any write but the two DELETEs that work while suspended, by anyone but Photon staff. */
  suspended: refused(403, 'organization_suspended', 'This organization is suspended: its phone system keeps running, but nothing can be changed. Contact Photon.'),
  /** Enrolling or making a code by Photon staff, whom tenant_ctx lets through. */
  suspended_device: refused(403, 'organization_suspended', 'This organization is suspended: its phones keep working, but no device can be added. Contact Photon.'),
  not_linked: refused(403, 'not_linked', 'This phone line isn\'t linked to you. Ask your admin to link it to your account.'),
  not_published: refused(409, 'not_published', 'This phone line isn\'t on the published phone system yet.'),
  adopted: refused(409, 'adopted', 'The PhotonVox app isn\'t available on this phone system yet.'),
  no_credential: refused(409, 'no_credential', 'This phone line isn\'t ready for the app yet. Publish the phone system, then try again.'),
  no_gateway: refused(409, 'no_gateway', 'The PhotonVox app isn\'t available on this phone system yet.'),
  site_not_reached: refused(403, 'site_not_reached', 'Your access doesn\'t include this line\'s site.'),
  too_many_devices: refused(409, 'too_many_devices', 'This line already has 10 devices. Sign one out first.'),
  key_in_use: refused(409, 'key_in_use', 'This device\'s key is already in use. Make a new key and try again.'),
  bad_proof: refused(422, 'bad_proof', 'The device couldn\'t prove that it holds its key.'),
  stale_proof: refused(422, 'stale_proof', 'The device\'s clock is more than five minutes off. Check its time and try again.'),
  /** PUT …/link for a user not on the published phone system (a 422 there, not the line's 409). */
  link_not_published: refused(422, 'not_published', 'This user isn\'t on the published phone system. Publish it first, then link.'),
  not_a_member: refused(422, 'not_a_member', 'Only a member of this organization can be linked to a phone user (not partner staff).'),
  too_many_codes: refused(409, 'too_many_codes', 'This organization already has 50 pairing codes waiting. Cancel some, or wait for them to expire.'),
  try_again: refused(503, 'try_again', 'No code could be made just now. Try again.'),
  no_phone_system: refused(404, 'no_phone_system', 'This organization has no phone system yet.'),
  /** Outside your sites, another organization's, or not there: a plain 404. */
  not_found: { status: 404, body: { detail: 'Not found' } } as Refused,
  /** The throttles (enrolling: 20 an hour a person; codes: 30 an hour an organization). */
  too_many: { status: 429, body: { detail: 'Too many attempts' } } as Refused,
  /** A body FastAPI could not validate (Pydantic's list, no code): here a key that is not the 91-byte uncompressed P-256 SPKI
   *  (devices.parse_public_key); also a published test key, a label with "<", a proof time out of range. */
  unreadable: { status: 422, body: { detail: [{ type: 'value_error', loc: ['body', 'public_key'],
    msg: 'Value error, a P-256 public key: uncompressed SubjectPublicKeyInfo in base64url', input: 'MDkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDIgAC', ctx: { error: {} } }] } } as Refused,
} satisfies Record<string, Refused>

/** The refusal codes of each route the web calls, as the types say them. */
export const ENROLL_CODES = every<EnrollRefusal>()('organization_suspended', 'not_linked', 'not_published', 'adopted', 'no_credential', 'no_gateway',
  'site_not_reached', 'too_many_devices', 'key_in_use', 'bad_proof', 'stale_proof')
export const CODE_CODES = every<CodeRefusal>()('organization_suspended', 'not_published', 'adopted', 'no_credential', 'no_gateway', 'too_many_codes',
  'try_again', 'no_phone_system')
export const LINK_CODES = every<LinkRefusal>()('not_published', 'not_a_member', 'no_phone_system', 'organization_suspended')

/** A refusal as fetch gives it (the pages' fakeFetch). */
export const response = (r: Refused): Response => new Response(JSON.stringify(r.body), { status: r.status })

/** A refusal as the Api client throws it (the hub's fake Api): its sentence, and `{code, detail}` as data. */
export const apiError = (r: Refused): ApiError => errorOf(r.status, r.body)
