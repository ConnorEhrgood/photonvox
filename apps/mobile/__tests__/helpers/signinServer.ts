// A scripted PhotonID and vox-api for the sign-in tests that run through the hub and the screens (the unit tests of src/auth have their own).

import { API, DEVICE, GATEWAY_URL, TENANT } from './harness'

export const ISSUER = 'https://id.vox.example'
export const CLIENT = '1234567890123'
export const PROJECT = '399485154214543363'
export const TENANT2 = '33333333-3333-4333-8333-333333333333'
const b64 = (o: unknown): string => Buffer.from(JSON.stringify(o)).toString('base64url')
export const TOKEN = `${b64({ alg: 'RS256' })}.${b64({ aud: [PROJECT], client_id: CLIENT })}.HUB-SIGNATURE-PART-1a2b3c`

/** Build values that turn the Sign in button on (the harness's fake native takes them as the build). */
export const OIDC_BUILD = { oidcIssuer: ISSUER, oidcClientId: CLIENT, oidcProject: PROJECT }

export interface Seen { method: string; url: string; headers: Record<string, string>; body?: string }
export type Reply = { status?: number; json?: unknown; throws?: boolean }
export type Routes = Record<string, Reply>

export const tenant = (id: string, name: string): Record<string, unknown> => ({
  id, name, status: 'active', source: 'direct', capabilities: ['vox.self.manage'],
})
export const line = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  phone_system_id: 'ps', user: 'ada', extension: '201', name: 'Ada Park', site_id: 's', ring: 'everywhere', state: 'ready', device_url: GATEWAY_URL, ...over,
})

export function signInServer(over: Routes = {}) {
  const seen: Seen[] = []
  const routes: Routes = {
    [`GET ${ISSUER}/.well-known/openid-configuration`]: {
      json: { issuer: ISSUER, authorization_endpoint: `${ISSUER}/oauth/v2/authorize`, token_endpoint: `${ISSUER}/oauth/v2/token` },
    },
    [`POST ${ISSUER}/oauth/v2/token`]: { json: { access_token: TOKEN, id_token: 'ID-TOKEN' } },
    [`GET ${API}/me`]: { json: { tenants: [tenant(TENANT, 'Hickory Church')] } },
    [`GET ${API}/tenants/${TENANT}/me/lines`]: { json: { lines: [line()], gateway: true } },
    [`POST ${API}/tenants/${TENANT}/me/devices`]: { status: 201, json: { device_id: DEVICE, gateway_url: GATEWAY_URL, line: { user: 'ada', extension: '201', name: 'Ada Park' } } },
    [`DELETE ${API}/me/devices/${DEVICE}`]: { json: {} },
    [`POST ${API}/devices/v1/pair`]: { status: 201, json: { device_id: DEVICE, tenant_id: TENANT, gateway_url: GATEWAY_URL, line: { user: 'ada', extension: '201', name: 'Ada Park' } } },
    [`POST ${API}/devices/v1/self/push`]: { json: {} },
    ...over,
  }
  const fetch = (async (url: string, init: { method?: string; headers?: Record<string, string>; body?: string }) => {
    const method = init.method ?? 'GET'
    seen.push({ method, url, headers: init.headers ?? {}, ...(init.body === undefined ? {} : { body: init.body }) })
    const r = routes[`${method} ${url}`]
    if (r === undefined) return { status: 404, json: async () => ({}) }
    if (r.throws === true) throw new TypeError('Network request failed')
    return { status: r.status ?? 200, json: async () => r.json }
  }) as unknown as typeof globalThis.fetch
  return { fetch, seen, routes }
}

/** What PhotonID's redirect looks like for the sign-in the browser was last sent to. */
export function callbackFor(browserUrls: readonly string[], query = (state: string): string => `code=AUTHCODE&state=${state}`): string {
  const url = browserUrls[browserUrls.length - 1] as string
  return `com.photonind.vox:/auth/callback?${query(new URL(url).searchParams.get('state') as string)}`
}
