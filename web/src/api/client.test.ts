import { describe, expect, it, vi } from 'vitest'
import { RenewalError } from '../ph-auth/signin'
import { ApiError, createApi, describeError, RENEWAL_FAILED } from './client'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })

function api(fetchImpl: typeof fetch, token: string | null = 'tok', onUnauthorized = vi.fn()) {
  return { onUnauthorized, a: createApi({ baseUrl: 'https://x.test', getToken: async () => token, onUnauthorized, fetchImpl }) }
}

describe('describeError', () => {
  it('uses a string detail as is', () => expect(describeError(422, { detail: 'Slot is taken' })).toBe('Slot is taken'))
  it('uses the sentence the API wrote for a coded error', () =>
    expect(describeError(403, { detail: { code: 'outranked', detail: 'You can only limit people with a lower role than yours.' } })).toMatch(/lower role/))
  it('flattens FastAPI validation errors to field: message', () =>
    expect(describeError(422, { detail: [{ loc: ['body', 'width'], msg: 'must be > 0' }, { loc: ['body'], msg: 'bad' }] }))
      .toBe('width: must be > 0; bad'))
  it('falls back to friendly text by status', () => {
    expect(describeError(403, null)).toMatch(/permission/)
    expect(describeError(404, {})).toBe('This is not here any more: it may have been removed, or your access to it has changed. Reload the page.')
    expect(describeError(429, {})).toMatch(/Too many/)
    // The server's own two words are no sentence for a person, and a check's sentence is said as it was written.
    expect(describeError(500, { detail: 'Internal Server Error' })).toMatch(/^Something went wrong on our side \(error 500\)/)
    expect(describeError(404, { detail: 'Not found' })).toMatch(/^This is not here any more/)
    expect(describeError(418, {})).toBe('That didn’t work (error 418).')
    expect(describeError(422, { detail: [{ loc: ['body', 'visitor_email'], msg: 'Value error, That is not an email address.' }] })).toBe('That is not an email address.')
    expect(describeError(422, { detail: [{ loc: ['body', 'visitor_name'], msg: 'Field required' }] })).toBe('visitor name: Field required')
    expect(describeError(500, {})).toBe('Something went wrong on our side (error 500). Try again in a minute; if it keeps happening, contact Photon.')
  })
})

describe('createApi', () => {
  it('sends the bearer token and JSON body, and parses the response', async () => {
    const f = vi.fn(async () => json(200, { ok: 1 }))
    const { a } = api(f as unknown as typeof fetch)
    expect(await a.post('/things', { a: 1 })).toEqual({ ok: 1 })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://x.test/things')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok')
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('application/json')
    expect(init.body).toBe('{"a":1}')
  })

  it('omits Authorization with no token and handles 204', async () => {
    const f = vi.fn(async () => new Response(null, { status: 204 }))
    const { a } = api(f as unknown as typeof fetch, null)
    expect(await a.put('/x')).toBeUndefined()
    await a.del('/x')
    expect(((f.mock.calls[0] as unknown as [string, RequestInit])[1].headers as Record<string, string>).Authorization).toBeUndefined()
  })

  it('on 401 calls onUnauthorized and throws a friendly error', async () => {
    const { a, onUnauthorized } = api((async () => json(401, {})) as unknown as typeof fetch)
    await expect(a.get('/me')).rejects.toMatchObject({ status: 401, detail: expect.stringMatching(/sign in again/) })
    expect(onUnauthorized).toHaveBeenCalledOnce()
  })

  it('turns API errors into ApiError with a readable detail', async () => {
    const { a } = api((async () => json(409, { detail: 'That slot is already booked' })) as unknown as typeof fetch)
    const err = await a.post('/b', {}).catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 409, message: 'That slot is already booked' })
  })

  it('tolerates a non-JSON error body', async () => {
    const { a } = api((async () => new Response('<html>', { status: 502 })) as unknown as typeof fetch)
    await expect(a.get('/x')).rejects.toMatchObject({ detail: 'Something went wrong on our side (error 502). Try again in a minute; if it keeps happening, contact Photon.' })
  })

  it('PhotonID unreachable while renewing (RenewalError) is a retryable request error, not a sign-out, and sends nothing', async () => {
    const f = vi.fn(async () => json(200, {}))
    const onUnauthorized = vi.fn()
    const a = createApi({ baseUrl: 'https://x.test', getToken: async () => { throw new RenewalError() }, onUnauthorized, fetchImpl: f as unknown as typeof fetch })
    await expect(a.get('/x')).rejects.toMatchObject({ name: 'ApiError', status: 0, detail: RENEWAL_FAILED })
    expect(f).not.toHaveBeenCalled()
    expect(onUnauthorized).not.toHaveBeenCalled()
  })

  it('any other failure of the token source is passed on as it is', async () => {
    const a = createApi({ baseUrl: 'https://x.test', getToken: async () => { throw new Error('storage broken') }, onUnauthorized: vi.fn(), fetchImpl: vi.fn() as unknown as typeof fetch })
    await expect(a.get('/x')).rejects.toThrow('storage broken')
  })

  it('PATCH sends a JSON body', async () => {
    const f = vi.fn(async () => json(200, { ok: 2 }))
    const { a } = api(f as unknown as typeof fetch)
    expect(await a.patch('/things/1', { b: 2 })).toEqual({ ok: 2 })
    const init = (f.mock.calls[0] as unknown as [string, RequestInit])[1]
    expect(init.method).toBe('PATCH')
    expect(init.body).toBe('{"b":2}')
  })

  it('reports network failures plainly', async () => {
    const { a } = api((async () => { throw new TypeError('failed to fetch') }) as unknown as typeof fetch)
    await expect(a.get('/x')).rejects.toMatchObject({ status: 0, detail: expect.stringMatching(/Can’t reach the server/) })
  })

  it('blobUrl returns an object URL for protected files', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:abc')
    const { a } = api((async () => new Response(new Blob(['x']), { status: 200 })) as unknown as typeof fetch)
    expect(await a.blobUrl('/img')).toBe('blob:abc')
  })

  it('handles an empty 200 body', async () => {
    const { a } = api((async () => new Response('', { status: 200 })) as unknown as typeof fetch)
    expect(await a.get('/x')).toBeUndefined()
  })
})
