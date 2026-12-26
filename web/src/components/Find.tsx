/** Above a long list: a box that keeps the rows with what was typed. Shown from this many rows on; a short list is read faster than searched. */
export const FIND_FROM = 13

export function Find({ what, value, onChange }: { what: string; value: string; onChange: (v: string) => void }) {
  return <input type="search" className="ph-input pv-people-find" aria-label={`Find ${what}`} placeholder={`Find ${what}`} autoComplete="off" value={value} onChange={(e) => onChange(e.target.value)} />
}

/** Whether one of a row's texts holds what was typed; a phone number is found by its digits, however it is written. */
export function matches(typed: string, ...texts: (string | null | undefined)[]): boolean {
  const q = typed.trim().toLowerCase()
  if (!q) return true
  if (texts.some((t) => t?.toLowerCase().includes(q))) return true
  const digits = q.replace(/\D/g, '')
  return digits.length >= 3 && /^[\d\s()+.-]+$/.test(q) && texts.some((t) => t?.replace(/\D/g, '').includes(digits))
}

/** Which site a page shows: tabs for a few sites, a picker for many (sixty tabs would fill the screen before the page starts). */
export function SiteTabs({ sites, value, onPick }: { sites: { id: string; slug: string; name: string }[]; value: string; onPick: (slug: string) => void }) {
  const all = [{ id: '', slug: '', name: 'All sites' }, ...sites]
  if (sites.length > 8) return (
    <select className="ph-input pv-site-pick" aria-label="Site" value={value} onChange={(e) => onPick(e.target.value)}>{all.map((x) => <option key={x.id} value={x.slug}>{x.name}</option>)}</select>
  )
  return (
    <nav className="ph-tabs pv-dash-sites" aria-label="Sites">
      {all.map((x) => <button key={x.id} type="button" className={value === x.slug ? 'active' : ''} aria-current={value === x.slug ? 'page' : undefined} onClick={() => onPick(x.slug)}>{x.name}</button>)}
    </nav>
  )
}
