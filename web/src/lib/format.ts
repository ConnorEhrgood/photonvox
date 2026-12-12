/** "5 minutes ago", for a status line. */
export function ago(iso: string, now: number = Date.now()): string {
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000))
  if (s < 90) return 'just now'
  const m = Math.round(s / 60)
  if (m < 90) return `${m} minutes ago`
  const h = Math.round(m / 60)
  if (h < 36) return `${h} hours ago`
  return `${Math.round(h / 24)} days ago`
}

/** "1 call", "3 calls"; `many` for an irregular plural. */
export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`

/** A call's length: "45s", "3:05", "1h 12m". */
export const length = (s: number) => (s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`)

/** A time of day ("3:10 PM") in the site's time zone, or null. */
export const timeIn = (iso: string | null | undefined, tz?: string) =>
  iso ? new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: tz }) : null

/** A North American number as "(412) 555-0100"; anything else as given. */
export const phone = (n: string) => {
  const d = n.replace(/\D/g, '').slice(-10)
  return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : n
}

/** A time today as "3:10 PM"; an earlier one says which day ("yesterday 6:28 PM", "Nov 10, 6:28 PM"), in the site's time zone. */
export function whenIn(iso: string | null | undefined, tz?: string, now: Date = new Date()): string | null {
  if (!iso) return null
  const day = (d: Date) => d.toLocaleDateString('en-CA', { timeZone: tz })
  const t = new Date(iso)
  const time = timeIn(iso, tz)
  if (day(t) === day(now)) return time
  if (day(t) === day(new Date(now.getTime() - 864e5))) return `yesterday ${time}`
  return `${t.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: tz })}, ${time}`
}
