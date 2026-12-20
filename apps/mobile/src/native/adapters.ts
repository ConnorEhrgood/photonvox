// The glue between the native contract and `@photonvox/calling`'s platform interfaces (docs/A1-PLAN.md §11.2): what the calling engine
// needs from this platform and the modules give. Pure TypeScript over the contract's interfaces, so it runs (and is tested) on the fakes.
// react-native-webrtc's MediaAdapter is not here: it belongs to the media lane.

import { base64url, fromBase64url, slotOf } from '@photonvox/calling'
import type { DeviceRecord, DeviceState, KeyMaker, KeyStore, Signer, Socket, Transport } from '@photonvox/calling'
import type { CellularState, PVKeystore, PVSecureStore, PVSocket, PVSocketEvents, SocketId } from './contract'
import type { TypedEvents } from './events'

// --- Keys -------------------------------------------------------------------------------------------------------------------------

export interface KeystoreKeyMakerOptions {
  /** A fresh alias for a new key (the enrollment makes the key before it knows its device id). */
  newAlias?: () => string
}

let aliasCounter = 0
const defaultAlias = (): string => `pv-device-${Date.now().toString(36)}-${(aliasCounter++).toString(36)}`

/** KeyMaker over PVKeystore: the key is the alias (a string), the private half never leaves the Keystore. */
export function keystoreKeyMaker(keystore: PVKeystore, options: KeystoreKeyMakerOptions = {}): KeyMaker<string> {
  const newAlias = options.newAlias ?? defaultAlias
  return {
    async generate() {
      const alias = newAlias()
      await keystore.ensureKey(alias)
      return alias
    },
    async signer(alias): Promise<Signer> {
      const { publicKeySpki } = await keystore.ensureKey(alias)
      const spki = fromBase64url(publicKeySpki)
      if (spki === null) throw new Error('PVKeystore returned a public key that is not base64url')
      return {
        publicKeySpki: () => spki,
        async sign(bytes) {
          const sig = fromBase64url(await keystore.sign(alias, base64url(bytes)))
          if (sig === null) throw new Error('PVKeystore returned a signature that is not base64url')
          return sig
        },
      }
    },
  }
}

/** A device record as PVSecureStore keeps it (JSON under `device:<slot>`); `keys` is the Keystore alias. */
const recordKey = (slot: string): string => `device:${slot}`

/** KeyStore over PVSecureStore + PVKeystore. `remove` is the wipe: the record and the key both go. */
export function deviceKeyStore(secureStore: PVSecureStore, keystore: PVKeystore): KeyStore<string> {
  return {
    async get(slot): Promise<DeviceRecord<string> | undefined> {
      const text = await secureStore.get(recordKey(slot))
      if (text === null) return undefined
      try {
        return JSON.parse(text) as DeviceRecord<string>
      } catch {
        return undefined
      }
    },
    put: (slot, record) => secureStore.set(recordKey(slot), JSON.stringify(record)),
    async remove(slot) {
      const text = await secureStore.get(recordKey(slot))
      await secureStore.remove(recordKey(slot))
      if (text !== null) {
        try {
          await keystore.deleteKey((JSON.parse(text) as DeviceRecord<string>).keys)
        } catch {
          // a record that does not parse has no alias to delete; the record itself is gone
        }
      }
    },
  }
}

export { slotOf }

// --- The signaling transport ------------------------------------------------------------------------------------------------------

export interface SocketTransportOptions {
  /** Pins for every connection (BuildConfig / developer settings); empty = normal TLS. */
  spkiPinsBase64?: readonly string[]
  headers?: Record<string, string>
}

/** `@photonvox/calling`'s Transport over PVSocket: resolves once the socket is open with the subprotocol the server agreed to. */
export function pvSocketTransport(socket: PVSocket, events: TypedEvents<PVSocketEvents>, options: SocketTransportOptions = {}): Transport {
  type Handlers = { open: (protocol: string) => void; message: (text: string) => void; close: (code: number, reason: string) => void }
  const handlers = new Map<SocketId, Handlers>()
  // Events can come before open() has told us the id (PVSocket.open's comment); they wait here until the id is claimed.
  const early = new Map<SocketId, (h: Handlers) => void>()
  const route = (id: SocketId, f: (h: Handlers) => void): void => {
    const h = handlers.get(id)
    if (h !== undefined) f(h)
    else {
      const before = early.get(id)
      early.set(id, (x) => {
        before?.(x)
        f(x)
      })
    }
  }
  events.on('open', (e) => route(e.socketId, (h) => h.open(e.protocol)))
  events.on('message', (e) => route(e.socketId, (h) => h.message(e.text)))
  events.on('close', (e) => route(e.socketId, (h) => h.close(e.code, e.reason)))

  return {
    open: (url, protocol) =>
      new Promise<Socket>((resolve, reject) => {
        let message: ((text: string) => void) | undefined
        let closed: ((code: number, reason: string) => void) | undefined
        const queued: string[] = []
        let opened = false
        let id: SocketId | undefined
        const finish = (): void => {
          if (id !== undefined) {
            handlers.delete(id)
            early.delete(id)
          }
        }
        const h: Handlers = {
          open: (agreed) => {
            if (agreed !== protocol) {
              reject(new Error('the gateway did not agree to the subprotocol'))
              if (id !== undefined) void socket.close(id, 1000, '').catch(() => undefined)
              return
            }
            opened = true
            resolve({
              send: (text) => {
                if (id !== undefined) void socket.send(id, text).catch(() => undefined)
              },
              close: (code = 1000, reason = '') => {
                if (id !== undefined) void socket.close(id, code, reason).catch(() => undefined)
              },
              onMessage: (cb) => {
                message = cb
                for (const t of queued.splice(0)) cb(t)
              },
              onClose: (cb) => {
                closed = cb
              },
            })
          },
          message: (text) => {
            if (!opened) return
            if (message === undefined) queued.push(text)
            else message(text)
          },
          close: (code, reason) => {
            finish()
            if (opened) closed?.(code, reason)
            else reject(new Error(`the link closed before it opened (${code})`))
          },
        }
        socket
          .open(url, [protocol], [...(options.spkiPinsBase64 ?? [])], { ...(options.headers ?? {}) })
          .then((socketId) => {
            id = socketId
            handlers.set(socketId, h)
            early.get(socketId)?.(h)
            early.delete(socketId)
          }, reject)
      }),
  }
}

// --- 911 ---------------------------------------------------------------------------------------------------------------------------

/** PVDevice's cellular state as `route()` reads it (docs/A1-PLAN.md §11.4). The SIM never blocks a handoff, so 'unknown' reads as 'absent'. */
export function routeDeviceState(cell: CellularState, osSaysEmergency?: boolean): DeviceState {
  return {
    platform: 'android',
    hasPhoneRadio: cell.hasTelephony,
    cellular: cell.serviceState === 'power_off' ? 'radio_off' : cell.serviceState,
    airplaneMode: cell.airplaneMode,
    sim: cell.simState === 'unknown' ? 'absent' : cell.simState,
    ...(osSaysEmergency === undefined ? {} : { osSaysEmergency }),
  }
}
