import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { App } from '../App'
import type { RecordKind } from '../api/monitor'
import { OWNER, meWith, renderApp } from '../test/helpers'

const kind = (over: Partial<RecordKind>): RecordKind => ({ key: '911-calls', title: '911 calls', period: '5 years', counts_from: 'the call', deletes: false, stored: 14, due: 0,
  before: '2021-12-23T12:00:00Z', oldest: [], ...over })
const MAIL = kind({ key: 'alert-mail', title: 'Other alert email', period: '90 days', counts_from: 'the email', stored: 1212, due: 52,
  oldest: [{ since: '2026-09-02T15:00:00Z', organization: 'Cedar Works', what: 'Main office is offline' }, { since: '2026-09-03T15:00:00Z', organization: null, what: 'The daily summary' }] })
const page = (kinds: RecordKind[], me = { ...meWith(OWNER), is_staff: true }) => renderApp(<App />, { route: '/platform/records', me, routes: { 'GET /platform/retention': { kinds } }, bare: true })

describe('Platform, Records', () => {
  it('says how long each kind is kept, what would go, and that nothing is deleted', async () => {
    page([kind({}), MAIL])
    const row = (await screen.findByText('911 calls')).closest('tr')!
    expect(row).toHaveTextContent('5 years after the call')
    expect(within(row).getByText('Off')).toBeInTheDocument()
    expect(screen.getByText(/Nothing is deleted now: the figures show what would be\./)).toBeInTheDocument()
    await userEvent.click(screen.getByText('Other alert email: would be deleted (52)'))
    expect(screen.getByText('Sep 2, 2026 · Cedar Works · Main office is offline')).toBeInTheDocument()
    expect(screen.getByText('Sep 3, 2026 · Photon · The daily summary')).toBeInTheDocument()
    expect(screen.getByText('The oldest 2 are shown. 50 more not shown.')).toBeInTheDocument()
    expect(screen.queryByText(/^911 calls: /)).toBeNull()             // nothing past its period: no list
  })

  it('with a kind switched on it says so', async () => {
    page([kind({}), { ...MAIL, deletes: true, due: 2 }])
    expect(await screen.findByText('On, daily')).toBeInTheDocument()
    expect(screen.getByText('Other alert email: deleted at the next daily clean-up (2)')).toBeInTheDocument()
    expect(screen.queryByText(/Nothing is deleted now/)).toBeNull()
    expect(screen.queryByText(/not shown/)).toBeNull()
  })
})
