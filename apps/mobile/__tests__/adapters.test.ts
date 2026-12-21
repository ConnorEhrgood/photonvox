import { SIGNATURE_BYTES, SPKI_BYTES, enrollProof, fromBase64url, isP256Spki, route } from '@photonvox/calling'
import type { CellularState, PVSocket, PVSocketEvents } from '../src/native/contract'
import { MemoryEmitter, typedEvents } from '../src/native/events'
import { deviceKeyStore, keystoreKeyMaker, pvSocketTransport, routeDeviceState } from '../src/native/adapters'
import { createFakeNative } from '../src/native/fakes'

describe('keystoreKeyMaker', () => {
  test('a generated key signs through the Keystore: a 91-byte SPKI and a 64-byte P1363 signature', async () => {
    const b = createFakeNative()
    const keys = keystoreKeyMaker(b.native.keystore, { newAlias: () => 'k1' })
    const alias = await keys.generate()
    expect(alias).toBe('k1')
    expect(b.fake.aliases.has('k1')).toBe(true)
    const signer = await keys.signer(alias)
    expect(signer.publicKeySpki()).toHaveLength(SPKI_BYTES)
    expect(isP256Spki(signer.publicKeySpki())).toBe(true)
    const sig = await signer.sign(new TextEncoder().encode('hello'))
    expect(sig).toHaveLength(SIGNATURE_BYTES)
  })

  test('the calling package accepts it: an enrollment proof is made and is 64 bytes of base64url', async () => {
    const b = createFakeNative()
    const keys = keystoreKeyMaker(b.native.keystore)
    const signer = await keys.signer(await keys.generate())
    const proof = await enrollProof(signer, 'tenant-1', 'ada', 1_800_000_000)
    expect(fromBase64url(proof.sig)).toHaveLength(SIGNATURE_BYTES)
  })

  test('a signature that is not the right length is refused by the calling package, not hidden here', async () => {
    const b = createFakeNative()
    const keys = keystoreKeyMaker({ ...b.native.keystore, sign: async () => 'AAAA' })
    const signer = await keys.signer(await keys.generate())
    await expect(enrollProof(signer, 't', 'u', 1)).rejects.toThrow()
  })

  test('two generated keys get different aliases', async () => {
    const b = createFakeNative()
    const keys = keystoreKeyMaker(b.native.keystore)
    expect(await keys.generate()).not.toBe(await keys.generate())
  })
})

describe('deviceKeyStore', () => {
  test('put, get, and the wipe removes the record and the key', async () => {
    const b = createFakeNative()
    const store = deviceKeyStore(b.native.secureStore, b.native.keystore)
    const keys = keystoreKeyMaker(b.native.keystore, { newAlias: () => 'dev-key' })
    const alias = await keys.generate()
    const record = { device_id: 'd1', gateway_url: 'wss://gw.example/v1/device', keys: alias, created_at: '2026-12-20T10:00:00.000Z' }
    expect(await store.get('t:u')).toBeUndefined()
    await store.put('t:u', record)
    expect(await store.get('t:u')).toEqual(record)
    await store.remove('t:u')
    expect(await store.get('t:u')).toBeUndefined()
    expect(await b.native.keystore.hasKey('dev-key')).toBe(false)
    await store.remove('t:u') // again: nothing to do, no error
  })

  test('a record that does not parse reads as none, and is removed', async () => {
    const b = createFakeNative()
    await b.native.secureStore.set('device:t:u', '{not json')
    const store = deviceKeyStore(b.native.secureStore, b.native.keystore)
    expect(await store.get('t:u')).toBeUndefined()
    await store.remove('t:u')
    expect(await b.native.secureStore.get('device:t:u')).toBeNull()
  })
})

const flush = async (): Promise<void> => {
  for (let i = 0; i < 5; i++) await Promise.resolve()
}

describe('pvSocketTransport', () => {
  const PROTOCOL = 'photonvox.calling.v1'

  test('opens with the subprotocol, the pins and the headers; frames go both ways; the close arrives', async () => {
    const b = createFakeNative()
    const transport = pvSocketTransport(b.native.socket, b.events.PVSocket, { spkiPinsBase64: ['pin1'], headers: { 'X-A': '1' } })
    const socket = await transport.open('wss://gw.example/v1/device', PROTOCOL)
    const rec = [...b.fake.sockets.values()][0]
    expect(rec).toMatchObject({ url: 'wss://gw.example/v1/device', subprotocols: [PROTOCOL], spkiPinsBase64: ['pin1'], headers: { 'X-A': '1' } })
    const got: string[] = []
    socket.onMessage((t) => got.push(t))
    const closed = jest.fn()
    socket.onClose(closed)
    b.fake.serverSend(rec.id, 'one')
    b.fake.serverSend(rec.id, 'two')
    socket.send('hello')
    await flush()
    expect(got).toEqual(['one', 'two'])
    expect(rec.sent).toEqual(['hello'])
    b.fake.serverClose(rec.id, 4410, 'signed_out')
    expect(closed).toHaveBeenCalledWith(4410, 'signed_out')
  })

  test('frames that arrive before onMessage is set are delivered when it is', async () => {
    const b = createFakeNative()
    const transport = pvSocketTransport(b.native.socket, b.events.PVSocket)
    const socket = await transport.open('wss://gw.example', PROTOCOL)
    const rec = [...b.fake.sockets.values()][0]
    b.fake.serverSend(rec.id, 'early')
    const got: string[] = []
    socket.onMessage((t) => got.push(t))
    expect(got).toEqual(['early'])
  })

  test('close() from the app closes the native socket and the close event reaches onClose', async () => {
    const b = createFakeNative()
    const socket = await pvSocketTransport(b.native.socket, b.events.PVSocket).open('wss://gw.example', PROTOCOL)
    const closed = jest.fn()
    socket.onClose(closed)
    socket.close(1000, 'bye')
    await flush()
    expect(closed).toHaveBeenCalledWith(1000, 'bye')
  })

  test('a refused connection rejects open (error, then close 1006)', async () => {
    const b = createFakeNative()
    b.fake.failNextOpen('pin_mismatch')
    await expect(pvSocketTransport(b.native.socket, b.events.PVSocket).open('wss://gw.example', PROTOCOL)).rejects.toThrow('1006')
  })

  test('a server that does not agree to the subprotocol rejects open and closes the socket', async () => {
    const b = createFakeNative()
    b.fake.serverProtocol('')
    await expect(pvSocketTransport(b.native.socket, b.events.PVSocket).open('wss://gw.example', PROTOCOL)).rejects.toThrow('subprotocol')
    await flush()
    expect([...b.fake.sockets.values()][0].state).toBe('closed')
  })

  test('events that come before open() resolves are not lost', async () => {
    // A socket layer that emits `open` and a first frame BEFORE it resolves the id: the worst order the real module may produce.
    const emitter = new MemoryEmitter()
    const events = typedEvents<PVSocketEvents>('PVSocket', emitter)
    const socket: PVSocket = {
      open: async () => {
        emitter.emit('PVSocket.open', { socketId: 7, protocol: PROTOCOL })
        emitter.emit('PVSocket.message', { socketId: 7, text: 'first' })
        return 7
      },
      send: async () => undefined,
      close: async () => undefined,
    }
    const opened = await pvSocketTransport(socket, events).open('wss://gw.example', PROTOCOL)
    const got: string[] = []
    opened.onMessage((t) => got.push(t))
    expect(got).toEqual(['first'])
  })
})

describe('routeDeviceState: the PVDevice reading as route() takes it', () => {
  const cell = (c: Partial<CellularState>): CellularState => ({ hasTelephony: true, serviceState: 'in_service', airplaneMode: false, simState: 'ready', ...c })
  const config = { emergency: ['911'], outsidePrefixes: ['9'] }

  test('a phone with service hands 911 to the dialer', () => {
    expect(route('911', routeDeviceState(cell({})), config)).toMatchObject({ action: 'handoff', kind: 'emergency' })
    expect(route('9-911', routeDeviceState(cell({ simState: 'absent', serviceState: 'emergency_only' })), config).action).toBe('handoff')
  })

  test('power_off reads as radio_off, and an Android phone in airplane mode still hands off', () => {
    expect(routeDeviceState(cell({ serviceState: 'power_off' }), undefined).cellular).toBe('radio_off')
    expect(route('911', routeDeviceState(cell({ serviceState: 'power_off', airplaneMode: true })), config).action).toBe('handoff')
  })

  test('a tablet with no telephony places 911 over PhotonVox', () => {
    expect(route('911', routeDeviceState(cell({ hasTelephony: false, serviceState: 'out_of_service', simState: 'unknown' })), config).action).toBe('voip911')
  })

  test('an unknown SIM reads as absent, and the OS verdict is passed on', () => {
    const s = routeDeviceState(cell({ simState: 'unknown' }), true)
    expect(s.sim).toBe('absent')
    expect(s.osSaysEmergency).toBe(true)
    expect('osSaysEmergency' in routeDeviceState(cell({}))).toBe(false)
  })
})


describe('the fake PVDevice (the contract the sign-in relies on)', () => {
  test('randomBytes: base64url of 16 to 64 bytes, deterministic per seed, different on every call; other counts reject invalid_count', async () => {
    const a = createFakeNative({ randomSeed: 1 })
    const b = createFakeNative({ randomSeed: 1 })
    const one = await a.native.device.randomBytes(48)
    expect(one).toMatch(/^[A-Za-z0-9_-]{64}$/u)
    expect(await b.native.device.randomBytes(48)).toBe(one)
    expect(await a.native.device.randomBytes(48)).not.toBe(one)
    expect(await a.native.device.randomBytes(16)).toHaveLength(22)
    for (const bad of [15, 65, 0, -1, 20.5]) await expect(a.native.device.randomBytes(bad)).rejects.toMatchObject({ code: 'invalid_count' })
  })

  test('openBrowser records the URL; a failure rejects once with the code asked for', async () => {
    const f = createFakeNative()
    await f.native.device.openBrowser('https://id.example/x')
    expect(f.fake.browserUrls).toEqual(['https://id.example/x'])
    f.fake.failNextBrowser('browser_blocked')
    await expect(f.native.device.openBrowser('https://id.example/y')).rejects.toMatchObject({ code: 'browser_blocked' })
    await f.native.device.openBrowser('https://id.example/z')
    expect(f.fake.browserUrls).toEqual(['https://id.example/x', 'https://id.example/z'])
  })
})
