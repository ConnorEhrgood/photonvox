import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// @photonvox/calling is used from source (docs/A1-PLAN.md D17, option B): no workspace, web/package-lock.json unchanged. The same aliases are
// in vitest.config.ts and, as `paths`, in tsconfig.app.json. Exact matches only, so '@photonvox/calling/web' is not read as a subpath of the other.
export const callingAlias = [
  { find: /^@photonvox\/calling$/, replacement: fileURLToPath(new URL('../packages/calling/src/core/index.ts', import.meta.url)) },
  { find: /^@photonvox\/calling\/web$/, replacement: fileURLToPath(new URL('../packages/calling/src/web/index.ts', import.meta.url)) },
]

// What the dev server may serve under /@fs/: web/ itself and @photonvox/calling's source (docs/A1-PLAN.md P0).
export const devServerAllow = ['.', '../packages/calling/src']

/** Where the dev server (and `vite preview`) listens: this machine, or with DEV_LAN=1 every address. */
export const devServerHost = (lan: string | undefined): string | true => (lan === '1' ? true : '127.0.0.1')

// 5183 is PhotonVox's dev port: the sister products' dev servers use 5175 and 5180-5182, so none collide.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: callingAlias },
  // The dev server answers on this machine only: whoever reaches it can run code here if Vite has a flaw (December audit DEP-8). DEV_LAN=1 opens it to the
  // network while a phone has to reach the page. Either way it may serve only web/ and the package's source beside it, never the repo root (api/, engine/,
  // env files). Paths are relative to web/. src/calling/devServer.test.ts holds this.
  server: { port: 5183, strictPort: true, host: devServerHost(process.env.DEV_LAN), fs: { allow: devServerAllow } },
})
