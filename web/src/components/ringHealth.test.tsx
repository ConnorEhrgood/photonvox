import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import * as API from '../api/fixtures'
import type { AppDevice } from '../api/types'
import { RingHealth, ringHealth } from './RingHealth'

const phone = (o: Partial<AppDevice>): AppDevice => ({ ...API.TEAM_DEVICES.devices[0], platform: 'android', wake: 'fcm', ...o })
const said = (...problems: string[]) => ({ ring: { problems, checked_at: new Date().toISOString() } })

describe('whether a phone can ring', () => {
  it('says nothing of a device that never said anything (an older app, an older server) or that can ring', () => {
    for (const d of [phone({}), phone(said()), phone({ ring: undefined, unwakeable_at: undefined })]) {
      expect(ringHealth(d)).toBeNull()
    }
    const { container } = render(<RingHealth d={phone(said())} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('names what makes calls silent first, then a phone that can’t be woken, then what holds calls back', () => {
    expect(ringHealth(phone({ ...said('full_screen', 'notifications', 'background'), unwakeable_at: '2026-12-22T10:00:00Z' }))).toEqual(
      ['error', 'Can’t ring', 'Calls make no sound: notifications are off for the app, the phone does not let the app run in the background.'])
    expect(ringHealth(phone({ ...said('push'), unwakeable_at: '2026-12-22T10:00:00Z' }))?.slice(0, 2)).toEqual(['warning', 'Can’t be woken'])
    expect(ringHealth(phone(said('full_screen', 'stay_connected', 'push')))).toEqual(
      ['warning', 'May not ring', 'a locked phone shows only a small notification, it rings only while the app is open.'])
    expect(ringHealth(phone(said('something_newer')))).toEqual(['warning', 'May not ring', 'something on the phone holds calls back.'])
  })

  it('shows it as a badge with words, and when the phone said so', () => {
    render(<RingHealth d={phone(said('channel'))} />)
    expect(screen.getByText('Can’t ring')).toBeInTheDocument()
    expect(screen.getByText(/Calls make no sound: the app’s call sound is off\. The phone said so just now\. The app on the phone shows how to fix it\./)).toBeInTheDocument()
  })

  it('does not say the phone said so when it is the phone system that can’t wake it', () => {
    render(<RingHealth d={phone({ ...said(), unwakeable_at: '2026-12-22T10:00:00Z' })} />)
    expect(screen.getByText(/add it again\./)).toBeInTheDocument()
    expect(screen.queryByText(/The phone said so/)).toBeNull()
  })
})
