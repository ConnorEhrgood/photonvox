// The PhotonID sign-in's protocol parts (src/auth/oidc.ts, pkce.ts) with no phone and no network: PKCE, the authorize URL, the callback and the
// code exchange.

import { fromBase64url } from '@photonvox/calling'
import { SIGNIN_MESSAGES, SignInError, authorizeUrl, describeToken, discover, exchangeCode, isCallback, originOf, parseCallback, tokenBody } from '../src/auth/oidc'
import { RANDOM_BYTES, challengeOf, verifierAndState } from '../src/auth/pkce'

const ISSUER = 'https://id.example'
const CFG = { issuer: ISSUER, clientId: '1234567890123', project: '399485154214543363' }
const EP = { authorization: `${ISSUER}/oauth/v2/authorize`, token: `${ISSUER}/oauth/v2/token` }
const DOC = { issuer: ISSUER, authorization_endpoint: EP.authorization, token_endpoint: EP.token }

type Reply = { status?: number; json?: unknown; throws?: boolean; badJson?: boolean }
function fetcher(reply: Reply) {
  const seen: Array<{ url: string; init: RequestInit & { signal?: AbortSignal } }> = []
  const f = (async (url: string, init: RequestInit) => {
    seen.push({ url, init })
    if (reply.throws === true) throw new TypeError('Network request failed')
    return { status: reply.status ?? 200, json: async () => { if (reply.badJson === true) throw new Error('not json'); return reply.json } }
  }) as unknown as typeof fetch
  return { f, seen }
}
const code = async (p: Promise<unknown>): Promise<string | undefined> => p.then(() => undefined, (e: unknown) => (e as SignInError).code)

describe('PKCE', () => {
  test('the RFC 7636 appendix B vector: verifier -> challenge', () => {
    expect(challengeOf('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM')
  })

  test('48 bytes make a 43-character verifier and a 22-character state, from different bytes', () => {
    const bytes = Uint8Array.from({ length: RANDOM_BYTES }, (_, i) => i * 5 + 1)
    const { verifier, state } = verifierAndState(bytes)
    expect(verifier).toMatch(/^[A-Za-z0-9_-]{43}$/u)
    expect(state).toMatch(/^[A-Za-z0-9_-]{22}$/u)
    expect([...(fromBase64url(verifier) as Uint8Array)]).toEqual([...bytes.subarray(0, 32)])
    expect([...(fromBase64url(state) as Uint8Array)]).toEqual([...bytes.subarray(32, 48)])
    expect(() => verifierAndState(new Uint8Array(47))).toThrow()
  })
})

describe('originOf and isCallback', () => {
  test.each([
    ['https://ID.example/x?y#z', 'https://id.example'],
    ['http://10.10.0.80:8085', 'http://10.10.0.80:8085'],
    ['https://user@id.example/', null],
    ['ftp://id.example', null],
    ['id.example', null],
  ])('originOf(%s) is %s', (url, want) => expect(originOf(url)).toBe(want))

  test('the redirect is recognized by its scheme and path, and nothing else is', () => {
    expect(isCallback('com.photonind.vox:/auth/callback?code=a&state=b')).toBe(true)
    expect(isCallback('com.photonind.vox:///auth/callback?code=a')).toBe(true)
    expect(isCallback('com.photonind.vox:/auth/callback')).toBe(true)
    for (const no of ['photonvox://pair?c=ABCD2345', 'com.photonind.vox:/auth/other?code=a', 'com.photonind.vox:/auth/callbackx', 'https://x/auth/callback', '']) expect(isCallback(no)).toBe(false)
  })
})

describe('the verified link (December audit, APP-16)', () => {
  const LINK = 'https://app.vox.example/android/auth/callback'
  const cfg = { ...CFG, redirect: LINK }

  test('it is what PhotonID is asked for and what the code is traded with', () => {
    expect(new URL(authorizeUrl(cfg, EP, 's', 'c')).searchParams.get('redirect_uri')).toBe(LINK)
    expect(tokenBody(cfg, 'code', 'v')).toContain(`redirect_uri=${encodeURIComponent(LINK)}`)
    expect(new URL(authorizeUrl(CFG, EP, 's', 'c')).searchParams.get('redirect_uri')).toBe('com.photonind.vox:/auth/callback')
  })

  test("only that link brings an answer back, not the scheme another app can claim, and the other way round", () => {
    expect(isCallback(`${LINK}?code=a&state=s`, LINK)).toBe(true)
    expect(isCallback('https://APP.vox.example/android/auth/callback?code=a', LINK)).toBe(true) // a host has no case
    for (const no of [
      'com.photonind.vox:/auth/callback?code=a&state=s', 'http://app.vox.example/android/auth/callback?code=a', 'https://app.vox.example.evil.example/android/auth/callback?code=a',
      'https://app.vox.example/android/auth/callback/x?code=a', 'https://app.vox.example/android/AUTH/callback?code=a', 'https://app.vox.example?x=/android/auth/callback', '',
    ]) expect(isCallback(no, LINK)).toBe(false)
    expect(isCallback(`${LINK}?code=a`)).toBe(false)
    expect(parseCallback(`${LINK}?code=a&state=s#x`, 's', LINK)).toEqual({ code: 'a' })
    expect(() => parseCallback('com.photonind.vox:/auth/callback?code=a&state=s', 's', LINK)).toThrow(SignInError)
    expect(() => parseCallback(LINK, 's', LINK)).toThrow(SignInError)
  })
})

describe('discover', () => {
  test('reads the endpoints, asks the issuer\'s own well-known address, and times out with an abort signal', async () => {
    const { f, seen } = fetcher({ json: DOC })
    expect(await discover(f, `${ISSUER}/`, false)).toEqual(EP)
    expect(seen[0]?.url).toBe(`${ISSUER}/.well-known/openid-configuration`)
    expect(seen[0]?.init.method).toBe('GET')
    expect(seen[0]?.init.signal).toBeDefined()
  })

  test.each([
    ['another issuer in the document', { ...DOC, issuer: 'https://evil.example' }],
    ['an authorization endpoint on another origin', { ...DOC, authorization_endpoint: 'https://evil.example/authorize' }],
    ['a token endpoint on another origin', { ...DOC, token_endpoint: 'https://id.example.evil.example/token' }],
    ['an http endpoint (release build)', { ...DOC, token_endpoint: 'http://id.example/token' }],
    ['a missing endpoint', { issuer: ISSUER, authorization_endpoint: EP.authorization }],
    ['a document that is not an object', 'hello'],
    ['null', null],
  ])('%s -> bad_discovery', async (_n, json) => {
    expect(await code(discover(fetcher({ json }).f, ISSUER, false))).toBe('bad_discovery')
  })

  test('a non-200 answer, and an answer that is not JSON, are bad_discovery; no answer is network', async () => {
    expect(await code(discover(fetcher({ status: 404, json: DOC }).f, ISSUER, false))).toBe('bad_discovery')
    expect(await code(discover(fetcher({ badJson: true }).f, ISSUER, false))).toBe('bad_discovery')
    expect(await code(discover(fetcher({ throws: true }).f, ISSUER, false))).toBe('network')
  })

  test('http endpoints on an http issuer are taken in a debug build only', async () => {
    const http = 'http://10.10.0.80:8085'
    const doc = { issuer: http, authorization_endpoint: `${http}/oauth/v2/authorize`, token_endpoint: `${http}/oauth/v2/token` }
    expect(await discover(fetcher({ json: doc }).f, http, true)).toEqual({ authorization: doc.authorization_endpoint, token: doc.token_endpoint })
    expect(await code(discover(fetcher({ json: doc }).f, http, false))).toBe('bad_discovery')
  })

  test('a request that never answers is cut off by the timeout (the abort signal fires) and is network', async () => {
    jest.useFakeTimers()
    try {
      const f = ((_u: string, init: { signal: AbortSignal }) =>
        new Promise((_, reject) => init.signal.addEventListener('abort', () => reject(new TypeError('aborted'))))) as unknown as typeof fetch
      const p = code(discover(f, ISSUER, false, 50))
      await jest.advanceTimersByTimeAsync(60)
      expect(await p).toBe('network')
    } finally {
      jest.useRealTimers()
    }
  })
})

describe('authorizeUrl', () => {
  test('has exactly the listed parameters, encoded, with the project audience and without offline_access', () => {
    const url = authorizeUrl(CFG, EP, 'STATE_1-x', 'CHALLENGE_2-y')
    expect(url.startsWith(`${EP.authorization}?`)).toBe(true)
    const pairs = url.slice(EP.authorization.length + 1).split('&').map((p) => p.split('=') as [string, string])
    expect(pairs.map(([k]) => k)).toEqual(['response_type', 'client_id', 'redirect_uri', 'scope', 'state', 'code_challenge', 'code_challenge_method', 'prompt'])
    const q = Object.fromEntries(pairs.map(([k, v]) => [k, decodeURIComponent(v)]))
    expect(q).toEqual({
      response_type: 'code', client_id: CFG.clientId, redirect_uri: 'com.photonind.vox:/auth/callback',
      scope: `openid urn:zitadel:iam:org:project:id:${CFG.project}:aud`, state: 'STATE_1-x', code_challenge: 'CHALLENGE_2-y', code_challenge_method: 'S256', prompt: 'login',
    })
    expect(q.scope).not.toContain('offline_access')
    expect(url).toContain('redirect_uri=com.photonind.vox%3A%2Fauth%2Fcallback') // encoded
    expect(url).toContain('scope=openid%20urn%3Azitadel')
    expect(url).not.toContain(' ')
  })

  test('an authorization endpoint that already has a query gets & not a second ?', () => {
    expect(authorizeUrl(CFG, { ...EP, authorization: `${EP.authorization}?x=1` }, 's', 'c')).toContain('?x=1&response_type=code')
  })
})

describe('parseCallback', () => {
  const STATE = 'abcDEF123_-'
  const ok = (q: string): string => `com.photonind.vox:/auth/callback?${q}`

  test('a good callback gives the code, in the one-slash and the three-slash form, with escapes decoded', () => {
    expect(parseCallback(ok(`code=C0DE&state=${STATE}`), STATE)).toEqual({ code: 'C0DE' })
    expect(parseCallback(`com.photonind.vox:///auth/callback?state=${STATE}&code=a%2Bb%20c`, STATE)).toEqual({ code: 'a+b c' })
    expect(parseCallback(ok(`code=1&state=${STATE}&session_state=x#frag`), STATE)).toEqual({ code: '1' })
  })

  test('access_denied is "cancelled"; an unknown client is "not_set_up"; any other error is "denied"', () => {
    expect(() => parseCallback(ok(`error=access_denied&error_description=No&state=${STATE}`), STATE)).toThrow(SIGNIN_MESSAGES.cancelled)
    expect(() => parseCallback(ok(`error=invalid_client&state=${STATE}`), STATE)).toThrow(SIGNIN_MESSAGES.not_set_up)
    expect(() => parseCallback(ok(`error=unauthorized_client&state=${STATE}`), STATE)).toThrow(SIGNIN_MESSAGES.not_set_up)
    expect(() => parseCallback(ok(`error=server_error&state=${STATE}`), STATE)).toThrow(SIGNIN_MESSAGES.denied)
  })

  test.each([
    ['a wrong state', `code=a&state=other`, 'state_mismatch'],
    ['no state', 'code=a', 'state_mismatch'],
    ['an error with a wrong state (the state is checked first)', 'error=access_denied&state=other', 'state_mismatch'],
    ['a duplicate code', `code=a&code=b&state=${STATE}`, 'bad_callback'],
    ['a duplicate state', `code=a&state=${STATE}&state=${STATE}`, 'bad_callback'],
    ['no code', `state=${STATE}`, 'bad_callback'],
    ['an empty code', `code=&state=${STATE}`, 'bad_callback'],
    ['a bad escape', `code=%zz&state=${STATE}`, 'bad_callback'],
  ])('%s', (_n, query, want) => {
    let got = ''
    try {
      parseCallback(ok(query), STATE)
    } catch (e) {
      got = (e as SignInError).code
    }
    expect(got).toBe(want)
  })

  test('a wrong path, a wrong scheme, and no query are bad_callback', () => {
    for (const url of ['com.photonind.vox:/auth/other?code=a&state=' + STATE, 'photonvox:/auth/callback?code=a&state=' + STATE, 'com.photonind.vox:/auth/callback']) {
      expect(() => parseCallback(url, STATE)).toThrow(SIGNIN_MESSAGES.bad_callback)
    }
  })
})

describe('exchangeCode', () => {
  test('posts the form exactly (no secret), to the token endpoint, and reads only the access token', async () => {
    const { f, seen } = fetcher({ json: { access_token: 'AT', id_token: 'IDT', token_type: 'Bearer', expires_in: 3600 } })
    expect(await exchangeCode(f, EP.token, CFG, 'C0 DE', 'VERIFIER')).toBe('AT')
    expect(seen).toHaveLength(1)
    expect(seen[0]?.url).toBe(EP.token)
    expect(seen[0]?.init.method).toBe('POST')
    expect(seen[0]?.init.headers).toEqual({ 'content-type': 'application/x-www-form-urlencoded', accept: 'application/json' })
    expect(seen[0]?.init.body).toBe(
      `grant_type=authorization_code&code=C0%20DE&redirect_uri=com.photonind.vox%3A%2Fauth%2Fcallback&client_id=${CFG.clientId}&code_verifier=VERIFIER`,
    )
    expect(tokenBody(CFG, 'x', 'y')).not.toContain('client_secret')
  })

  test.each([
    ['invalid_grant', 400, { error: 'invalid_grant' }, 'expired'],
    ['an unknown client', 400, { error: 'invalid_client' }, 'not_set_up'],
    ['an unauthorized client', 401, { error: 'unauthorized_client' }, 'not_set_up'],
    ['another error', 400, { error: 'invalid_request' }, 'token_failed'],
    ['a 500', 500, null, 'token_failed'],
    ['a 200 with no access token', 200, { id_token: 'x' }, 'token_failed'],
    ['a 200 with an empty access token', 200, { access_token: '' }, 'token_failed'],
    ['a 200 with a non-string access token', 200, { access_token: 5 }, 'token_failed'],
  ])('%s', async (_n, status, json, want) => {
    expect(await code(exchangeCode(fetcher({ status, json }).f, EP.token, CFG, 'c', 'v'))).toBe(want)
  })

  test('no answer is network', async () => {
    expect(await code(exchangeCode(fetcher({ throws: true }).f, EP.token, CFG, 'c', 'v'))).toBe('network')
  })
})

describe('describeToken (debug screens only)', () => {
  const jwt = (claims: unknown): string => `h.${Buffer.from(JSON.stringify(claims)).toString('base64url')}.s`

  test('names the audience and client, never the token', () => {
    const t = jwt({ aud: ['111', '222'], client_id: '333', sub: 'secret-subject' })
    const text = describeToken(t)
    expect(text).toBe('aud 111,222; client 333')
    expect(text).not.toContain(t)
    expect(describeToken(jwt({ aud: '9', azp: 'web' }))).toBe('aud 9; client web')
    expect(describeToken(jwt({}))).toBe('aud (none); client (none)')
  })

  test('an opaque token and a broken one are said so in words', () => {
    expect(describeToken('opaque-token-with-no-dots')).toContain('not a JWT')
    expect(describeToken('a.%%%.c')).toBe('the token could not be read')
    expect(describeToken('a.bm90IGpzb24.c')).toBe('the token could not be read')
  })
})

describe('SignInError', () => {
  test('every failure has a sentence and none shows a server, a code or a token', () => {
    for (const [k, v] of Object.entries(SIGNIN_MESSAGES)) {
      expect(v.length).toBeGreaterThan(10)
      expect(v).not.toMatch(/token|secret|code=|http/iu)
      expect(new SignInError(k as keyof typeof SIGNIN_MESSAGES).message).toBe(v)
    }
  })
})
