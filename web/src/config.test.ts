import { describe, expect, it } from 'vitest'
import { parseGatewayOrigins, readConfig, wsOrigin } from './config'

const VITE = { VITE_API_URL: 'http://dev-api', VITE_OIDC_ISSUER: 'http://dev-id', VITE_OIDC_CLIENT_ID: 'dev-client', VITE_OIDC_AUDIENCE_PROJECT: 'dev-project' }

describe('web settings', () => {
  it('development reads Vite’s variables and defaults the directory app', () => {
    expect(readConfig(undefined, VITE)).toEqual({ apiUrl: 'http://dev-api', oidcIssuer: 'http://dev-id', oidcClientId: 'dev-client', oidcAudienceProject: 'dev-project', directoryAppUrl: 'https://account.photonind.com',
      directoryApiUrl: 'https://api.account.photonind.com', directoryAudienceProject: '', gatewayOrigins: [] })
  })
  it('a release image’s injected values win, name by name; an empty one counts as unset', () => {
    const c = readConfig({ VITE_API_URL: 'https://api.vox.photonind.com', VITE_OIDC_ISSUER: '', VITE_DIRECTORY_APP_URL: 'https://account.example' }, VITE)
    expect(c.apiUrl).toBe('https://api.vox.photonind.com')
    expect(c.oidcIssuer).toBe('http://dev-id')
    expect(c.directoryAppUrl).toBe('https://account.example')
  })
  it('missing everywhere is an empty string, which the app reports as a misconfiguration rather than crashing', () => {
    expect(readConfig(undefined, {}).apiUrl).toBe('')
  })
  it('the gateways come from the build only, never from an injected value (the CSP is written from the same build argument)', () => {
    const c = readConfig({ VITE_GATEWAY_ORIGINS: 'wss://evil.example' } as never, { ...VITE, VITE_GATEWAY_ORIGINS: 'wss://10.10.0.60:8443, wss://gw.example.com:443' })
    expect(c.gatewayOrigins).toEqual(['wss://10.10.0.60:8443', 'wss://gw.example.com'])
  })
  it('a gateway origin that is not wss://host[:port] is left out', () => {
    expect(parseGatewayOrigins('ws://plain:80 wss://UPPER.example wss://ok.example/path wss://ok.example;script-src https://x wss://good.example')).toEqual(['wss://good.example'])
    expect(parseGatewayOrigins(undefined)).toEqual([])
  })
  it('an IPv6 gateway is never listed: a CSP source cannot hold one, and vox-api’s set-gateway refuses one (A1-PLAN §13.4)', () => {
    expect(parseGatewayOrigins('wss://[2606:4700:4700::1111]:8443 wss://[fd00::60] wss://gw1.vox.example')).toEqual(['wss://gw1.vox.example'])
  })
  it('a WebSocket URL’s origin drops the path and the default port', () => {
    expect(wsOrigin('wss://10.10.0.60:8443/v1/device')).toBe('wss://10.10.0.60:8443')
    expect(wsOrigin('wss://GW.example.com:443/v1/device')).toBe('wss://gw.example.com')
    expect(wsOrigin('https://gw.example.com/v1/device')).toBeNull()
    expect(wsOrigin('not a url')).toBeNull()
  })
})
