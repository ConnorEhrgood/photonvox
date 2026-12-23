import type { Dashboard, Draft, EmergencyLineRow, SecondWay } from '../api/types'

/** The second way out for 911 (docs/911-SECOND-WAY-OUT.md), in plain words. */

/** The draft's numbers that are only there for a 911 call back over the second carrier: each with the number it follows. */
export function followers(draft: Draft): Record<string, string> {
  const out: Record<string, string> = {}
  for (const s of Object.values(draft.sites ?? {})) if (s.emergency_backup) out[s.emergency_backup.number] = s.emergency_number
  for (const u of Object.values(draft.users ?? {})) if (u.emergency_backup && u.caller_id) out[u.emergency_backup.number] = u.caller_id
  return out
}

/** "First Hickory Telephone, showing +1…. If it does not take the call: Telnyx, showing +1…." */
export function inOrder(ways: { carrier: string; number: string }[]): string {
  const [a, b] = ways
  if (!a) return ''
  return b ? `First ${a.carrier}, showing ${a.number}. If it does not take the call: ${b.carrier}, showing ${b.number}.` : `${a.carrier}, showing ${a.number}. There is no second way out.`
}

/** The same for a line of the staff page, with a second way out as the draft or the phones have it. */
export const lineWays = (first: string, line: EmergencyLineRow, second: SecondWay | null) => {
  const ways = [{ carrier: first, number: line.number }, ...(second ? [{ carrier: second.carrier_label, number: second.number }] : [])]
  return second?.leads ? ways.reverse() : ways
}

type Call = NonNullable<Dashboard['emergency']>[number]

/** How a 911 call ended, for the Dashboard: what the engine recorded, never whether help is coming. */
export function ending(e: Call, connected: string): string {
  if (e.way !== 'second') return e.answered ? `Connected for ${connected}.` : 'It did not connect.'
  if (e.answered) return `The first carrier did not take the call; it went out the second way and was connected for ${connected}.`
  return e.hung_up ? 'The first carrier did not take the call. The caller hung up before anybody answered the second way.'
    : 'Neither the first carrier nor the second took the call: nobody answered it.'
}
