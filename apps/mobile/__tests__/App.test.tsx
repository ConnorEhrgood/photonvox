import React from 'react'
import ReactTestRenderer from 'react-test-renderer'
import App from '../App'
import { createFakeNative, stubNative } from '../src/native/fakes'
import { runSelfTest } from '../src/selftest'

const texts = (root: ReactTestRenderer.ReactTestRenderer): string =>
  JSON.stringify(root.toJSON())

async function render(bundle: Parameters<typeof App>[0]['bundle']): Promise<ReactTestRenderer.ReactTestRenderer> {
  let r!: ReactTestRenderer.ReactTestRenderer
  await ReactTestRenderer.act(async () => {
    r = ReactTestRenderer.create(<App bundle={bundle} />)
  })
  await ReactTestRenderer.act(async () => {})
  return r
}

describe('App', () => {
  test('shows the name, the version and each module over the fakes', async () => {
    const r = await render(createFakeNative({ buildConfig: { apiOrigin: 'https://api.example', versionName: '9.9.9' } }))
    const t = texts(r)
    expect(t).toContain('PhotonVox')
    expect(t).toContain('9.9.9')
    expect(t).toContain('https://api.example')
    for (const m of ['PVKeystore', 'PVSecureStore', 'PVSocket', 'PVTelecom', 'PVForeground', 'PVDevice', 'PVPush']) expect(t).toContain(m)
    expect(t).toContain('Fake Phone')
    expect(t).not.toContain('not_implemented')
  })

  test('over the Kotlin stubs every module says not_implemented, and the app still renders', async () => {
    const r = await render(stubNative())
    const t = texts(r)
    expect(t).toContain('PhotonVox')
    expect(t.match(/not_implemented/g)).toHaveLength(7)
  })

  test('a build with no native modules says so instead of crashing', async () => {
    const r = await render(() => {
      throw new Error('native module PVKeystore is not linked in this build')
    })
    expect(texts(r)).toContain('not linked')
  })

  test('the self test calls the cheap method of every module', async () => {
    const b = createFakeNative()
    const rows = await runSelfTest(b.native)
    expect(rows.map((r) => r.module)).toEqual(['PVKeystore', 'PVSecureStore', 'PVSocket', 'PVTelecom', 'PVForeground', 'PVDevice', 'PVPush'])
    expect(rows.filter((r) => r.outcome !== 'ok')).toEqual([])
  })
})
