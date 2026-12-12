// The signaling client's link to the gateway, transport-agnostic (docs/A1-PLAN.md §11.1): a WebSocket in the browser and Electron
// (src/web/wsTransport.ts), react-native's WebSocket in A3, a fake in tests (test/fakeTransport.ts).

export interface Socket {
  /** One text frame. */
  send(text: string): void
  /** Closes the link. A device closes with 1000; it never needs another code. onClose still fires. */
  close(code?: number, reason?: string): void
  /** Text frames only; a binary frame is not part of the protocol and is dropped by the transport. */
  onMessage(cb: (text: string) => void): void
  /** Once, with the close code the far end sent (1006 when the link dropped without one). */
  onClose(cb: (code: number, reason: string) => void): void
}

export interface Transport {
  /**
   * Opens `url` with the WebSocket subprotocol `protocol`. Resolves once open, and only if the server agreed to that subprotocol;
   * rejects if the link cannot be opened.
   */
  open(url: string, protocol: string): Promise<Socket>
}
