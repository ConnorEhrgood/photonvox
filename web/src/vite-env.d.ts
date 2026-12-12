/// <reference types="vite/client" />
interface ImportMetaEnv {
  readonly VITE_API_URL: string
  readonly VITE_OIDC_ISSUER: string
  readonly VITE_OIDC_CLIENT_ID: string
  readonly VITE_OIDC_AUDIENCE_PROJECT: string
  /** Where "Manage organization" goes: the PhotonID directory app. */
  readonly VITE_DIRECTORY_APP_URL?: string
  readonly VITE_DEV_TOKEN_LOGIN?: string
  readonly VITE_DEV_TOKEN?: string
  /** The gateways the browser softphone may connect to, `wss://host[:port]`, separated by spaces or commas (docs/A1-PLAN.md §13.4). The
   *  image build writes the same list into the Content-Security-Policy's connect-src. */
  readonly VITE_GATEWAY_ORIGINS?: string
  /** Development only: the browser softphone runs against src/calling/fakeEngine.ts (tests' and screenshots' scripted gateway), never a
   *  real one. A production build leaves the fake out entirely (scripts/smoke-stack.sh checks the bundle). */
  readonly VITE_FAKE_CALLING?: string
}
interface ImportMeta {
  readonly env: ImportMetaEnv
}
