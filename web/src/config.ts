/** The web app's settings. A release image is built once and runs in any environment, so the host serves them at /config.js (deploy/web/Caddyfile writes it from the
 *  container's environment) as `window.PV_CONFIG`; a development build reads the same names from Vite's VITE_* variables. */
export interface AppConfig {
  apiUrl: string
  oidcIssuer: string
  oidcClientId: string
  oidcAudienceProject: string
  directoryAppUrl: string
  /** The PhotonID directory's API (the app switcher reads it with the person's token) and its project (asked for at sign-in, so the token
   *  also carries the directory's audience; production 398636902653100035, dev 398336253029777411). Empty: no switcher list. */
  directoryApiUrl: string
  directoryAudienceProject: string
  /** The gateways the browser softphone may connect to (docs/A1-PLAN.md §13.4): `wss://host[:port]` origins. Always the build's own list,
   *  never an injected one: the image's Content-Security-Policy (`connect-src`, web/Dockerfile) is written from the same build argument, so
   *  a gateway outside it could not be reached anyway. Empty: no browser calling in this build. */
  gatewayOrigins: string[]
}

type Raw = Partial<Record<'VITE_API_URL' | 'VITE_OIDC_ISSUER' | 'VITE_OIDC_CLIENT_ID' | 'VITE_OIDC_AUDIENCE_PROJECT' | 'VITE_DIRECTORY_APP_URL'
  | 'VITE_DIRECTORY_API_URL' | 'VITE_DIRECTORY_AUDIENCE_PROJECT' | 'VITE_GATEWAY_ORIGINS', string>>

/** A gateway origin as web/Dockerfile accepts it for the CSP: `wss://`, a lower-case host name or IPv4 address, an optional port. Never an
 *  IPv6 address: a CSP source cannot hold one (its grammar has no brackets), so vox-api's set-gateway refuses a device URL with one
 *  (manage.device_url_problem; docs/A1-PLAN.md §13.4). */
const GATEWAY_ORIGIN = /^wss:\/\/[a-z0-9.-]+(:[0-9]{1,5})?$/

/** The origin a WebSocket URL connects to, as the browser and the CSP compare it (`wss://h:443` is `wss://h`); null for anything but wss:. */
export function wsOrigin(url: string): string | null {
  try {
    const u = new URL(url)
    return u.protocol === 'wss:' ? `wss://${u.host}` : null
  } catch { return null }
}

/** VITE_GATEWAY_ORIGINS: origins separated by spaces or commas. One that is not `wss://host[:port]` is left out (the image build refuses it). */
export function parseGatewayOrigins(raw: string | undefined): string[] {
  return (raw ?? '').split(/[\s,]+/).filter((o) => GATEWAY_ORIGIN.test(o)).map((o) => wsOrigin(o)).filter((o): o is string => o !== null)
}

/** `injected` wins over `vite` per name, and an empty value counts as unset (an unfilled template must not hide a development value). */
export function readConfig(injected: Raw | undefined, vite: Raw): AppConfig {
  const pick = (k: keyof Raw) => (injected?.[k] ? injected[k]! : vite[k] ?? '')
  return {
    apiUrl: pick('VITE_API_URL'), oidcIssuer: pick('VITE_OIDC_ISSUER'), oidcClientId: pick('VITE_OIDC_CLIENT_ID'),
    oidcAudienceProject: pick('VITE_OIDC_AUDIENCE_PROJECT'), directoryAppUrl: pick('VITE_DIRECTORY_APP_URL') || 'https://account.photonind.com',
    directoryApiUrl: pick('VITE_DIRECTORY_API_URL') || 'https://api.account.photonind.com', directoryAudienceProject: pick('VITE_DIRECTORY_AUDIENCE_PROJECT'),
    gatewayOrigins: parseGatewayOrigins(vite.VITE_GATEWAY_ORIGINS),
  }
}

declare global { interface Window { PV_CONFIG?: Raw } }

export const config: AppConfig = readConfig(typeof window === 'undefined' ? undefined : window.PV_CONFIG, import.meta.env as unknown as Raw)
