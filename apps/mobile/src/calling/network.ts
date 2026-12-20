// Network changes, for "Stay connected": a new Wi-Fi or a switch to mobile data leaves the signaling socket hanging until the keepalive
// notices (60 s), so the hub drops it at once and the client reconnects (the engine then restarts ICE on any call that needs it).

export interface NetworkState {
  connected: boolean
  /** 'wifi', 'cellular', 'ethernet', 'none' ... as NetInfo names it. */
  type: string
}

export interface NetworkMonitor {
  /** Calls back with the current state, then on each change. Returns the unsubscribe. */
  subscribe(cb: (s: NetworkState) => void): () => void
}

/** NetInfo's monitor, when the module is linked; a monitor that never fires when it is not (the app still works, only slower to notice). */
export function netInfoMonitor(): NetworkMonitor {
  return {
    subscribe(cb) {
      try {
        const NetInfo = (require('@react-native-community/netinfo') as {
          default: { addEventListener(l: (s: { isConnected: boolean | null; type: string }) => void): () => void }
        }).default
        return NetInfo.addEventListener((s) => cb({ connected: s.isConnected === true, type: s.type }))
      } catch {
        return () => undefined
      }
    },
  }
}
