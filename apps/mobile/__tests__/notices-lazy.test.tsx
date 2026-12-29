// The notices list is large (every license text). It is read when the page opens, never when the app starts or Settings shows.

import React from 'react'
import { Linking } from 'react-native'
import { act, fireEvent, render, screen } from '@testing-library/react-native'
import { AppShell } from '../src/AppShell'
import { HubProvider } from '../src/calling/HubProvider'
import { harness } from './helpers/harness'

let mockReads = 0
jest.mock('../src/notices/notices.json', () => {
  mockReads++
  return jest.requireActual('../src/notices/notices.json')
})

beforeEach(() => {
  jest.spyOn(Linking, 'getInitialURL').mockResolvedValue(null)
  jest.spyOn(Linking, 'addEventListener').mockReturnValue({ remove: () => undefined } as never)
})
afterEach(() => jest.restoreAllMocks())

test('the app starts and Settings shows without reading the list; opening the page reads it once', async () => {
  const h = await harness()
  render(
    <HubProvider hub={h.hub}>
      <AppShell bundle={h.b} />
    </HubProvider>,
  )
  await act(async () => h.settle())
  const press = async (name: string): Promise<void> => {
    fireEvent.press(screen.getByRole('button', { name }))
    await act(async () => h.settle())
  }
  expect(mockReads).toBe(0)
  await press('Settings')
  expect(screen.getByRole('button', { name: 'Open-source notices' })).toBeTruthy()
  expect(mockReads).toBe(0)
  await press('Open-source notices')
  expect(mockReads).toBe(1)
  await press('Back')
  await press('Open-source notices')
  expect(mockReads).toBe(1)
})
