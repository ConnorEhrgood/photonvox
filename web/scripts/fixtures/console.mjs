// Settings → PhotonConsole connection's fixtures for scripts/screenshots.mjs (docs/STEP5-PLAN.md §3.11, WP10), shaped as api/app/tokens.py
// answers: GET /tenants/t1/integrations/console-tokens (one live token, used a few minutes ago, and a revoked one the page leaves out) and
// POST (the token made, in that answer only). Times are minutes before now.
export function consoleFixtures() {
  const ago = (min) => new Date(Date.now() - min * 60e3).toISOString().replace(/\.\d+Z$/, 'Z')
  const token = (o) => ({ id: 'c1', label: 'PhotonConsole', scope: 'vox:read', hint: 'Qw3r', created_at: ago(60 * 24 * 9), revoked_at: null,
    last_used_at: ago(2), expires_at: ago(-60 * 24 * 356), warnings: [], ...o })
  const path = '/tenants/t1/integrations/console-tokens'
  return {
    [`GET ${path}`]: [200, [token(), token({ id: 'c0', hint: 'Ab12', created_at: ago(60 * 24 * 40), revoked_at: ago(60 * 24 * 9) })]],
    [`POST ${path}`]: [201, token({ id: 'c2', hint: 'k7Hd', created_at: ago(0), last_used_at: null,
      token: 'pvx_console_Zq0dY3mVtR8pW1sLx6NcB4gKj2HuE9aFoTi5yXwQk7Hd' })],
  }
}
