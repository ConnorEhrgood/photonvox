import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { IntegrationToken } from '../api/types'
import { meWith, OWNER, renderApp, TECH_A, USER } from '../test/helpers'
import { ConsolePage, feedUrl } from './Console'
import { settingsTabs } from './Hubs'

const B = '/tenants/t1/integrations/console-tokens'
const T = (over: Partial<IntegrationToken> = {}): IntegrationToken => ({ id: 'c1', label: 'PhotonConsole', scope: 'vox:read', hint: 'Qw3r',
  created_at: '2026-12-12T15:00:00Z', revoked_at: null, last_used_at: null, expires_at: '2027-12-12T15:00:00Z', warnings: [], ...over })

describe('the PhotonConsole connection (STEP5-PLAN WP10)', () => {
  it('is a Settings tab for admins and owners, not users', () => {
    const can = (caps: string[]) => (c: string) => caps.includes(c)
    expect(settingsTabs(can(OWNER.capabilities)).map((t) => t.label)).toContain('PhotonConsole connection')
    expect(settingsTabs(can(TECH_A.capabilities)).map((t) => t.to)).toContain('console')
    expect(settingsTabs(can(USER.capabilities)).map((t) => t.to)).not.toContain('console')
  })

  it('says what PhotonConsole reads and where the token goes, and is no longer a page for later', async () => {
    renderApp(<ConsolePage />, { me: meWith(OWNER), routes: { [`GET ${B}`]: [] } })
    expect(await screen.findByText('Not connected.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'PhotonConsole connection' })).toBeInTheDocument()
    expect(screen.getByText(/which extensions and door stations have a phone registered/)).toBeInTheDocument()
    expect(screen.getByText(/never sees a caller’s full number or a phone’s address/)).toBeInTheDocument()
    expect(screen.getByText(feedUrl())).toBeInTheDocument()
    expect(feedUrl()).toMatch(/\/integrations\/console\/v1\/phone-systems$/)
    expect(screen.queryByText('Not built yet')).toBeNull()
  })

  it('makes a PhotonConsole token, shows it once, and revokes one with its own words', async () => {
    let tokens: IntegrationToken[] = [T({ id: 'old', hint: 'Zz99', last_used_at: '2026-12-12T15:05:00Z' })]
    const made: unknown[] = []
    const deleted: string[] = []
    const routes = {
      [`GET ${B}`]: () => tokens,
      [`POST ${B}`]: (body: unknown) => { made.push(body); const t = T({ id: 'new', token: 'pvx_console_secretsecretQw3r' }); tokens = [...tokens, { ...t, token: undefined }]; return t },
      [`DELETE ${B}/old`]: () => { deleted.push('old'); tokens = tokens.map((t) => (t.id === 'old' ? { ...t, revoked_at: '2026-12-12T16:00:00Z' } : t)); return null },
    }
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(<ConsolePage />, { me: meWith(TECH_A), routes })
    expect(await screen.findByText(/…Zz99/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Make another token' }))
    expect(await screen.findByText('pvx_console_secretsecretQw3r')).toBeInTheDocument()
    expect(made).toEqual([{ label: 'PhotonConsole', days: 365 }])
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    await userEvent.click(screen.getAllByRole('button', { name: 'Revoke' })[0])
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('PhotonConsole stops showing this phone system'))
    expect(deleted).toEqual(['old'])
    expect(await screen.findByText(/…Qw3r/)).toBeInTheDocument()
    expect(screen.queryByText(/…Zz99/)).toBeNull()
  })

  it('keeps a token when revoking is cancelled', async () => {
    const deleted: string[] = []
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderApp(<ConsolePage />, { me: meWith(OWNER), routes: { [`GET ${B}`]: [T()], [`DELETE ${B}/c1`]: () => { deleted.push('c1'); return null } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke' }))
    expect(deleted).toEqual([])
    expect(screen.getByText(/…Qw3r/)).toBeInTheDocument()
  })

  it('says why a token could not be made', async () => {
    const routes = { [`GET ${B}`]: [], [`POST ${B}`]: () => new Response(JSON.stringify({ detail: 'Not allowed' }), { status: 403 }) }
    renderApp(<ConsolePage />, { me: meWith(OWNER), routes })
    await userEvent.click(await screen.findByRole('button', { name: 'Make a token' }))
    expect(await screen.findByText(/Not allowed/)).toBeInTheDocument()
  })
})
