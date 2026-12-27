import type { Site } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { phone } from '../lib/format'
import { customerWords, dayAndZone, isOver, stateOf, stillThere } from '../lib/transfers'
import { useLoad } from '../lib/useLoad'
import type { useOnTheWay } from '../lib/useOnTheWay'
import { PHOTON_ZONE } from '../lib/useZone'
import { NumberList } from './NumberList'
import { StatusBadge } from './ui'
import '../transfers.css'

type Way = ReturnType<typeof useOnTheWay>

/** On a customer's Numbers page: the numbers that come from their old provider, where each group stands and its day. Nothing else, and nothing at all when there is none. */
export function OnTheWayCard({ way }: { way: Way }) {
  if (way.error && !way.list.length) return <p className="ph-hint">A part of this page couldn’t be read. <button type="button" className="ph-link-button" onClick={() => void way.reload()}>Try again</button></p>
  return way.list.length ? <Card way={way} /> : null
}

function Card({ way }: { way: Way }) {
  const { api } = useAuth()
  const { current } = useTenant()
  const sites = useLoad(() => api.get<Site[]>(`/tenants/${current!.id}/sites`), [api, current?.id])
  const tz = sites.data?.[0]?.timezone || PHOTON_ZONE
  const list = [...way.list].sort((a, b) => Number(isOver(a.state)) - Number(isOver(b.state)))
  return (
    <section className="ph-card pv-way" aria-labelledby="pv-way-h">
      <h2 id="pv-way-h">Numbers from your old provider</h2>
      <ul className="pv-plain">
        {list.map((x) => (
          <li key={x.numbers.join()} className="pv-way-group">
            <p><StatusBadge tone={x.state === 'attention' ? 'info' : stateOf(x.state).tone}>{customerWords(x.state)}</StatusBadge> {x.day && x.state !== 'canceled' && (isOver(x.state) ? `on ${dayAndZone(x.day, tz)}` : dayAndZone(x.day, tz))}</p>
            <NumberList numbers={x.numbers} />
            {x.state === 'canceled' && <p className="ph-hint">{x.numbers.length === 1 ? 'It stays' : 'They stay'} with your old provider.</p>}
          </li>
        ))}
      </ul>
      {way.away.size > 0 && <p className="ph-hint">Don’t cancel your old service before the numbers have moved, or you could lose them.</p>}
    </section>
  )
}

/** Under a choice of the number that calls out, or 911, show: why some of the numbers can't be chosen. */
export function StillThere({ numbers, away, id }: { numbers: string[]; away: ReadonlySet<string>; id?: string }) {
  const there = numbers.filter((n) => away.has(n))
  if (!there.length) return null
  return <small className="ph-hint" id={id}>{there.length === 1 ? stillThere(there[0]) : `${there.length} numbers are still with the old provider. They can be used for calls out and for 911 once they have moved.`}</small>
}
/** The numbers as options; one that is still with the old provider is there, and off. */
export const numberOptions = (numbers: string[], away: ReadonlySet<string>) =>
  numbers.map((n) => <option key={n} value={n} disabled={away.has(n)}>{phone(n)}{away.has(n) ? ' (still with the old provider)' : ''}</option>)
