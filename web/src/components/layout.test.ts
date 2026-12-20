import { describe, expect, it } from 'vitest'
import { isIntegrator } from './Layout'

describe('isIntegrator: who gets the Customers list', () => {
  const t = (source: string, role?: string) => ({ source, role })
  it('partner staff do, with one customer or several', () => {
    expect(isIntegrator([t('partner', 'admin')])).toBe(true)
    expect(isIntegrator([t('partner', 'user'), t('direct', 'user')])).toBe(true)
  })
  it('someone with one organization of their own does not', () => {
    expect(isIntegrator([t('direct', 'owner')])).toBe(false)
    expect(isIntegrator([])).toBe(false)
  })
  it('someone who runs at least one of several organizations of their own does', () => {
    expect(isIntegrator([t('direct', 'owner'), t('direct', 'user')])).toBe(true)
    expect(isIntegrator([t('direct', 'admin'), t('direct', 'admin')])).toBe(true)
  })
  it('someone who is only a user in several organizations does not: the organization switcher is all they need', () => {
    expect(isIntegrator([t('direct', 'user'), t('direct', 'user')])).toBe(false)
  })
})
