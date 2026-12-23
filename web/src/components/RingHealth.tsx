// Whether a phone with the PhotonVox app can ring (December audit, APP-5, VOX-B-14): what the phone last said about itself, and whether the phone
// system can still wake it. Shown beside the device, to its person and to their admins. Nothing is said of a device that never said anything.

import type { AppDevice } from '../api/types'
import { ago } from '../lib/format'
import { StatusBadge } from './ui'

/** The phone's own codes (contract/calling/v1 README, `ring_check`), in words. The first three: no sound at all. */
const SILENT: Record<string, string> = {
  notifications: 'notifications are off for the app', channel: 'the app’s call sound is off', background: 'the phone does not let the app run in the background',
}
const LESS: Record<string, string> = {
  full_screen: 'a locked phone shows only a small notification', stay_connected: 'it rings only while the app is open', push: 'it rings only while the app is open',
}

const CANNOT_WAKE = 'It rings only while the app is open. Open the app on that phone once; if this stays, sign it out here and add it again.'

/** [tone, badge, why] or null when nothing is wrong, or nothing is known. Codes this page does not know are named by none, but still count. */
export function ringHealth(d: AppDevice): ['error' | 'warning', string, string] | null {
  const problems = d.ring?.problems ?? []
  const silent = problems.filter((p) => p in SILENT).map((p) => SILENT[p])
  if (silent.length > 0) return ['error', 'Can’t ring', `Calls make no sound: ${silent.join(', ')}.`]
  if (d.unwakeable_at) return ['warning', 'Can’t be woken', CANNOT_WAKE]
  if (problems.length > 0) return ['warning', 'May not ring', `${[...new Set(problems.filter((p) => p in LESS).map((p) => LESS[p]))].join(', ') || 'something on the phone holds calls back'}.`]
  return null
}

export function RingHealth({ d }: { d: AppDevice }) {
  const found = ringHealth(d)
  if (!found) return null
  const [tone, badge, why] = found
  const itself = why !== CANNOT_WAKE && d.ring                  // (that the phone can't be woken is the phone system's finding, not the phone's)
  return (
    <div className="ph-hint">
      <StatusBadge tone={tone}>{badge}</StatusBadge> {why[0].toUpperCase()}{why.slice(1)}{itself ? ` The phone said so ${ago(itself.checked_at)}. The app on the phone shows how to fix it.` : ''}
    </div>
  )
}
