// What the Pair screen accepts: a code, the web app's link, the app's own link and its parameters (docs/A3-ANDROID.md, "The app").

import { cleanGatewayUrl, cleanOrigin, cleanPin, cleanPins, parsePairInput, splitPins } from '../src/pairing/link'

const PIN = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/AbCdE='
const DEBUG = { debug: true }
const RELEASE = { debug: false, apiOrigin: 'https://api.vox.example' }

describe('parsePairInput', () => {
  test.each(['ABCD-2345', 'abcd2345', ' abcd 2345 ', 'ABCD2345\n'])('a code as typed: %j', (typed) => {
    expect(parsePairInput(typed, RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345' } })
  })

  test.each(['', 'ABC', 'ABCD-234', 'ABCD-2345X', 'ABCD-0O1I', 'ßßßßßßßß', 'hello world'])('not a code: %j', (typed) => {
    expect(parsePairInput(typed, RELEASE)).toEqual({ ok: false, error: 'not_a_code' })
  })

  test("the web app's link carries the code in the fragment", () => {
    expect(parsePairInput('https://vox.example.com/pair#ABCD-2345', RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345' } })
    expect(parsePairInput('https://vox.example.com/pair/#abcd2345', RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345' } })
    expect(parsePairInput('https://vox.example.com/pair#nope', RELEASE)).toEqual({ ok: false, error: 'not_a_code' })
  })

  test.each([
    'https://evil.example',
    'https://api.vox.example.evil.example',
    'https://user.api.vox.example',
    'https://api.vox.example:8443',
  ])("a release build refuses a link's server that is not the configured one: %s", (origin) => {
    const link = `photonvox://pair?c=ABCD2345&a=${encodeURIComponent(origin)}&p=${encodeURIComponent(PIN)}`
    expect(parsePairInput(link, RELEASE)).toEqual({ ok: false, error: 'foreign_origin' })
    // with nothing configured nothing matches either
    expect(parsePairInput(link, { debug: false })).toEqual({ ok: false, error: 'foreign_origin' })
    // a debug build (a demo or dev stack) takes it
    expect(parsePairInput(link, DEBUG)).toMatchObject({ ok: true, input: { apiOrigin: origin } })
  })

  test("a release build takes the link's server when it is the configured one, whatever its case or trailing slash", () => {
    const link = `photonvox://pair?c=ABCD2345&a=${encodeURIComponent('https://API.vox.example/')}&p=${encodeURIComponent(PIN)}`
    expect(parsePairInput(link, RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345', apiOrigin: 'https://API.vox.example', pin: PIN } })
  })

  test('the app link with every parameter, percent-encoded as a QR code carries them', () => {
    const link = `photonvox://pair?c=ABCD-2345&a=${encodeURIComponent('https://api.vox.example')}&g=${encodeURIComponent('wss://gw.vox.example/v1/device')}&p=${encodeURIComponent(PIN)}`
    expect(parsePairInput(link, RELEASE)).toEqual({
      ok: true,
      input: { code: 'ABCD2345', apiOrigin: 'https://api.vox.example', gatewayUrl: 'wss://gw.vox.example/v1/device', pin: PIN },
    })
  })

  test("a '+' in an unencoded pin stays a plus (it is not a space)", () => {
    const r = parsePairInput(`photonvox://pair?c=ABCD2345&p=${PIN}`, RELEASE)
    expect(r).toEqual({ ok: true, input: { code: 'ABCD2345', pin: PIN } })
  })

  test('only c is required, and the scheme is not case sensitive', () => {
    expect(parsePairInput('PhotonVox://Pair?c=abcd2345', RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345' } })
    expect(parsePairInput('photonvox://pair/?c=abcd2345&a=&g=&p=', RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345' } })
  })

  test('a link without a code, or with a broken escape, is not a code', () => {
    expect(parsePairInput('photonvox://pair?a=https%3A%2F%2Fapi.example', RELEASE)).toEqual({ ok: false, error: 'not_a_code' })
    expect(parsePairInput('photonvox://pair?c=%E0%A4%A', RELEASE)).toEqual({ ok: false, error: 'not_a_code' })
    expect(parsePairInput('photonvox://pair?c=ABCD2345&a=%E0%A4%A', RELEASE)).toEqual({ ok: false, error: 'not_a_code' })
  })

  test('a repeated parameter keeps the first, and a parameter without a value is empty', () => {
    expect(parsePairInput('photonvox://pair?c=ABCD2345&c=WXYZ2345&flag', RELEASE)).toEqual({ ok: true, input: { code: 'ABCD2345' } })
  })

  test('bad origins, gateways and pins are refused by name', () => {
    expect(parsePairInput('photonvox://pair?c=ABCD2345&a=ftp%3A%2F%2Fx', DEBUG)).toEqual({ ok: false, error: 'bad_origin' })
    expect(parsePairInput('photonvox://pair?c=ABCD2345&g=https%3A%2F%2Fx', DEBUG)).toEqual({ ok: false, error: 'bad_gateway' })
    expect(parsePairInput('photonvox://pair?c=ABCD2345&p=short', DEBUG)).toEqual({ ok: false, error: 'bad_pin' })
  })

  test('cleartext http is for debug builds only; a ws gateway is refused in every build (it could never connect)', () => {
    const link = 'photonvox://pair?c=ABCD2345&a=http%3A%2F%2F192.168.1.5%3A8113&g=wss%3A%2F%2F192.168.1.5%3A8443%2Fv1%2Fdevice'
    expect(parsePairInput(link, DEBUG)).toEqual({ ok: true, input: { code: 'ABCD2345', apiOrigin: 'http://192.168.1.5:8113', gatewayUrl: 'wss://192.168.1.5:8443/v1/device' } })
    expect(parsePairInput(link, RELEASE)).toEqual({ ok: false, error: 'bad_origin' })
    expect(parsePairInput('photonvox://pair?c=ABCD2345&g=ws%3A%2F%2Fx', RELEASE)).toEqual({ ok: false, error: 'bad_gateway' })
    expect(parsePairInput('photonvox://pair?c=ABCD2345&g=ws%3A%2F%2F192.168.1.5%3A8080%2Fv1%2Fdevice', DEBUG)).toEqual({ ok: false, error: 'bad_gateway' })
  })

  test('a link with several pins (key rotation: p=<pinA>,<pinB>) keeps all of them', () => {
    const b = 'ZyXwVuTsRqPoNmLkJiHgFeDcBa9876543210+/ZyXwV='
    const link = (p: string): string => `photonvox://pair?c=ABCD2345&p=${encodeURIComponent(p)}`
    expect(parsePairInput(link(`${PIN},${b}`), DEBUG)).toEqual({ ok: true, input: { code: 'ABCD2345', pin: `${PIN},${b}` } })
    expect(parsePairInput(link(`${PIN},${PIN}`), DEBUG)).toEqual({ ok: true, input: { code: 'ABCD2345', pin: PIN } })
    expect(parsePairInput(`photonvox://pair?c=ABCD2345&p=${PIN},${b}`, DEBUG)).toMatchObject({ ok: true, input: { pin: `${PIN},${b}` } })
    for (const bad of [`${PIN},`, `,${PIN}`, `${PIN},short`, `${PIN},,${b}`]) expect(parsePairInput(link(bad), DEBUG)).toEqual({ ok: false, error: 'bad_pin' })
    expect(cleanPins([PIN, b, PIN, b, 'x'].join(','))).toBeNull()
    expect(splitPins(`${PIN},${b}`)).toEqual([PIN, b])
    expect(splitPins(undefined)).toEqual([])
    expect(splitPins(PIN)).toEqual([PIN])
  })
})

describe('cleaners', () => {
  test('cleanOrigin: scheme, host and port only', () => {
    expect(cleanOrigin('https://api.example/', false)).toBe('https://api.example')
    expect(cleanOrigin(' https://api.example:8443 ', false)).toBe('https://api.example:8443')
    expect(cleanOrigin('https://[fd00::1]:8443', false)).toBe('https://[fd00::1]:8443')
    for (const bad of ['https://api.example/path', 'https://user@api.example', 'https://api.example?x=1', 'api.example', '', 'javascript:alert(1)']) {
      expect(cleanOrigin(bad, true)).toBeNull()
    }
  })

  test('cleanGatewayUrl: wss, no credentials, query or fragment', () => {
    expect(cleanGatewayUrl('wss://gw.example/v1/device')).toBe('wss://gw.example/v1/device')
    expect(cleanGatewayUrl('wss://gw.example:8443')).toBe('wss://gw.example:8443')
    for (const bad of ['wss://u@gw.example', 'wss://gw.example/x?y=1', 'wss://gw.example/x#y', 'https://gw.example', 'ws://gw.example', '']) expect(cleanGatewayUrl(bad)).toBeNull()
  })

  test('cleanPin: 32 bytes of base64 or base64url, with or without padding, as padded standard base64', () => {
    expect(cleanPin(PIN)).toBe(PIN)
    expect(cleanPin(PIN.replace('=', ''))).toBe(PIN)
    expect(cleanPin(PIN.replaceAll('+', '-').replaceAll('/', '_'))).toBe(PIN)
    expect(cleanPin(` ${PIN} `)).toBe(PIN)
    expect(cleanPin('abc')).toBeNull()
    expect(cleanPin(`${PIN}A`)).toBeNull()
  })
})
