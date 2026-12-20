import { END_REASONS, STATES, type NoticeCode } from '@photonvox/calling'
import { describe, expect, it } from 'vitest'
import { BADGE, ERROR_TEXT, LINE_REASON, LINE_STATE, NOT_OFFERED, PHASE_TEXT, NOT_SET_UP, PRESENCE, ago, duration, endText, lineStateText, micHelp, noticeText, setupMore, showNumber, stateText, who } from './copy'
import type { LiveCall } from './hub'

const call = (o: Partial<LiveCall>): LiveCall => ({ id: 'c', slot: 't1:u', direction: 'out', state: 'active', remote: { number: '201' }, emergency: false, muted: false, startedAt: 0, ...o })

describe('the softphone’s words', () => {
  it('every notice has a sentence', () => {
    const codes: NoticeCode[] = ['call_failed', 'media_failed', 'reconnecting_media', 'hold_failed', 'resume_failed', 'transfer_failed', 'park_failed', 'parked',
      'no_microphone', 'emergency_waiting', 'emergency_no_line', 'control_lost']
    for (const code of codes) expect(noticeText({ code })).toMatch(/\.$|…$/)
    expect(noticeText({ code: 'emergency_no_line' })).toBe('This browser can’t reach the phone system. Call 911 from another phone now.')
    expect(noticeText({ code: 'parked', slot: '5901' })).toBe('Parked in 5901. Pick it up from any phone.')
    expect(noticeText({ code: 'parked', slot: null })).toBe('Parked.')
    expect(noticeText({ code: 'transfer_failed', error: 'not_allowed' })).toBe('The transfer didn’t go through. That number can’t be called from your line.')
    expect(noticeText({ code: 'call_failed', error: 'bad_request' })).toBe('Something went wrong with the call.')
    expect(noticeText({ code: 'media_failed', what: 'microphone' })).toBe('The microphone couldn’t be used.')
    expect(noticeText({ code: 'media_failed', what: 'ice' })).toBe('The call’s audio connection failed.')
    expect(noticeText({ code: 'media_failed', what: 'sdp' })).toBe('The call’s audio failed.')
    expect(Object.keys(ERROR_TEXT).length).toBeGreaterThan(5)
  })

  it('every line state a device cannot use has a sentence; a ready line with no session is just not callable', () => {
    for (const t of Object.values(LINE_STATE)) expect(t).toMatch(/\.$/)
    expect(lineStateText('adopted')).toBe(LINE_STATE.adopted)
    expect(lineStateText('no_gateway')).toBe(NOT_OFFERED)
    expect(lineStateText('ready')).toBe(NOT_SET_UP)
  })

  it('a line that is loading or unavailable says so in the card, never a bare badge', () => {
    expect(PHASE_TEXT.loading).toBe('Getting your line ready…')
    expect(PHASE_TEXT.line_unavailable).toBe('Your line isn’t available right now. It comes back on its own.')
  })

  it('every way a call ends has a sentence', () => {
    for (const reason of END_REASONS) expect(endText(call({ reason }))).toMatch(/\.$/)
    expect(endText(call({ reason: 'caller_gone', direction: 'in' }))).toBe('Missed call.')
    expect(endText(call({ reason: 'timeout', direction: 'out' }))).toBe('No answer.')
    expect(endText(call({ reason: 'parked', notice: { code: 'parked', slot: '5902' } }))).toBe('Parked in 5902.')
    expect(endText(call({ reason: 'failed', notice: { code: 'call_failed', error: 'busy' } }))).toBe('The line is busy.')
    expect(endText(call({ reason: 'failed', notice: { code: 'hold_failed' } }))).toBe('The call couldn’t be connected.')
    expect(endText(call({ reason: 'declined', direction: 'in', micBlocked: true }))).toBe('Missed: the microphone is blocked in this browser.')
    // A transfer that failed with the call already gone ends the call at once, so Recent calls is the only place that can say so.
    expect(endText(call({ reason: 'remote_hung_up', notice: { code: 'transfer_failed', error: 'call_gone', sip_status: 403 } })))
      .toBe('The transfer didn’t go through. The call had already ended.')
    // A transfer that failed earlier, the call kept and ended later, ends for its own reason.
    expect(endText(call({ reason: 'remote_hung_up', notice: { code: 'transfer_failed', error: 'not_allowed', sip_status: 403 } }))).toBe('They hung up.')
  })

  it('setting up says where calls will ring, for each ring setting (D10)', () => {
    expect(setupMore('everywhere')).toMatch(/^Calls to your extension ring here while this page is open, as well as on your desk phone\./)
    expect(setupMore('app')).toMatch(/ring here while this page is open, not on a desk phone\./)
    expect(setupMore('desk')).toMatch(/^You can make calls from here\. Calls to your extension ring only on your desk phone/)
    for (const r of ['everywhere', 'app', 'desk'] as const) expect(setupMore(r)).toMatch(/The browser will ask to use your microphone\.$/)
  })

  it('every state reads in words, and an answered call shows its time', () => {
    for (const state of STATES) expect(stateText(call({ state, reason: 'hung_up' }), 0)).not.toBe('')
    expect(stateText(call({ state: 'active', answeredAt: 1000 }), 66_000)).toBe('1:05')
    expect(duration(3_725_000)).toBe('1:02:05')
    expect(duration(-5)).toBe('0:00')
  })

  it('numbers read as people write them, names first', () => {
    expect(showNumber('+17245550199')).toBe('(724) 555-0199')
    expect(showNumber('7245550199')).toBe('(724) 555-0199')
    expect(showNumber('201')).toBe('201')
    expect(showNumber('+442079460000')).toBe('+442079460000')
    expect(who(call({ remote: { number: '+17245550199', name: 'Dana' } }))).toBe('Dana')
    expect(who(call({ remote: { number: '+17245550199' } }))).toBe('(724) 555-0199')
  })

  it('every colleague’s state has a word and an icon (never color alone), and parked calls say how long ago (P11)', () => {
    for (const p of Object.values(PRESENCE)) {
      expect(p.text).not.toBe('')
      expect(p.icon).not.toBe('')
    }
    expect(Object.keys(PRESENCE).sort()).toEqual(['available', 'offline', 'on_call', 'ringing'])
    const now = Date.parse('2026-12-15T14:00:00.000Z')
    expect(ago('2026-12-15T13:59:30.000Z', now)).toBe('just now')
    expect(ago('2026-12-15T14:00:30.000Z', now)).toBe('just now') // a clock a little ahead
    expect(ago('not a time', now)).toBe('just now')
    expect(ago('2026-12-15T13:56:00.000Z', now)).toBe('4 min ago')
    expect(ago('2026-12-15T11:59:00.000Z', now)).toBe('2 hr ago')
  })

  it('every phase has a badge word, every gateway reason a sentence, every browser microphone help', () => {
    for (const [, word] of Object.values(BADGE)) expect(word).not.toBe('')
    for (const s of Object.values(LINE_REASON)) expect(s).toMatch(/\.$/)
    for (const b of ['chrome', 'edge', 'firefox', 'safari', 'other'] as const) expect(micHelp(b)).toMatch(/reload this page\.$/)
  })
})
