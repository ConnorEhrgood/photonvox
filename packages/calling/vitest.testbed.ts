// vitest's globalSetup for test/web/e2e.gateway.test.ts (docs/A1-PLAN.md P7): starts vox-gateway-testbed (P6: the gateway and fakefs in one
// process on localhost, tests only) when it is built, and tells the test where it listens. Runs in Node, like vitest.config.ts, so it is
// not in the package's type checks.
//
// What the testbed is asked to do (P6 builds it to this):
//   vox-gateway-testbed -device <device_id>=<SPKI base64url>
//     registers that device, active, on one line in one domain (its registry holds the contract's TEST-ONLY device key; a real gateway may
//     refuse that key, the testbed must not), listens on 127.0.0.1 with TLS, and prints one line on stdout once it accepts connects:
//   VOX_TESTBED {"url": "wss://127.0.0.1:<port>/v1/device", "ca": "<path of a PEM the TLS certificate chains to>", "answer": "<a number fakefs answers>", "refuse": "<a number fakefs refuses a transfer to>"}
//     `ca` may be left out if the certificate is already trusted; `answer` defaults to 9196. `refuse` (P6b) is the number a transfer to
//     is reported refused (403), as FreeSWITCH reports one only with confirm-blind-transfer (the testbed's fakefs acts so; the `apps`
//     profile does not set it yet, docs/A1-PLAN.md §12.8 item 19); left out, the test of a refused transfer is skipped. SIGTERM stops it.
//   -colleague 202 (P11) adds a desk phone the testbed's vox-agent reports registered, for presence; the line names the device's own
//     `extension` and its `colleagues`. A testbed without them (built before P11) leaves them out, and the presence test is skipped.
// The binary is $VOX_GATEWAY_TESTBED, else .testbed/vox-gateway-testbed (make test-calling builds it there once
// gateway/cmd/vox-gateway-testbed exists). When it is not there, the e2e test is skipped and says why.

import { spawn } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import type { TestProject } from 'vitest/node'

const DEFAULT = fileURLToPath(new URL('./.testbed/vox-gateway-testbed', import.meta.url))
const VECTORS = fileURLToPath(new URL('../../contract/calling/v1/vectors.json', import.meta.url))
const STARTUP_MS = 20_000

export type Testbed = { url: string; answer: string; refuse?: string; extension?: string; colleagues?: string[]; deviceId: string } | { skip: string }
type Info = { url: string; ca?: string; answer?: string; refuse?: string; extension?: string; colleagues?: string[] }

export default async function setup(project: TestProject): Promise<() => void> {
  const bin = process.env['VOX_GATEWAY_TESTBED'] || DEFAULT
  if (!existsSync(bin)) {
    const skip = `vox-gateway-testbed is not built (looked for ${bin}); P6 builds it, and make test-calling builds it first once gateway/cmd/vox-gateway-testbed exists`
    console.log(`e2e: test/web/e2e.gateway.test.ts is skipped: ${skip}`)
    project.provide('testbed', { skip })
    return () => undefined
  }
  const v = JSON.parse(readFileSync(VECTORS, 'utf8')) as { keys: { device: { spki: string } }; signatures: { fields: { device_id: string } }[] }
  const deviceId = v.signatures[0]?.fields.device_id as string
  const child = spawn(bin, ['-device', `${deviceId}=${v.keys.device.spki}`, '-colleague', '202'], { stdio: ['ignore', 'pipe', 'inherit'] })
  const stop = (): void => void child.kill('SIGTERM')
  try {
    const info = await new Promise<Info>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`vox-gateway-testbed did not say VOX_TESTBED within ${STARTUP_MS} ms`)), STARTUP_MS)
      child.once('exit', (code) => reject(new Error(`vox-gateway-testbed exited (${code}) before it was ready`)))
      createInterface({ input: child.stdout }).on('line', (line) => {
        if (!line.startsWith('VOX_TESTBED ')) return
        clearTimeout(timer)
        resolve(JSON.parse(line.slice('VOX_TESTBED '.length)) as Info)
      })
    })
    // The workers start after this and read NODE_EXTRA_CA_CERTS when they do, so they trust the testbed's certificate.
    if (info.ca !== undefined) process.env['NODE_EXTRA_CA_CERTS'] = info.ca
    project.provide('testbed', {
      url: info.url, answer: info.answer ?? '9196', ...(info.refuse === undefined ? {} : { refuse: info.refuse }),
      ...(info.extension === undefined ? {} : { extension: info.extension, colleagues: info.colleagues ?? [] }), deviceId,
    })
  } catch (e) {
    stop()
    throw e
  }
  return stop
}

declare module 'vitest' {
  export interface ProvidedContext {
    testbed: Testbed
  }
}
