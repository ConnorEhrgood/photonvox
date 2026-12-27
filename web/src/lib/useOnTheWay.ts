import { useMemo } from 'react'
import { NUMBER_TRANSFERS, type OnTheWay } from '../api/transfers'
import { useAuth } from '../auth/AuthContext'
import { useTenant } from '../auth/TenantContext'
import { isOver } from './transfers'
import { useLoad } from './useLoad'

/** The organization's numbers that are still with the old provider (docs/PORTING.md): they can ring something here already, but no call out and no 911 call can show them yet. Where
 *  transfers aren't switched on, nothing is asked and nothing is said. A failure is only said on the Numbers page: elsewhere the API refuses such a number by itself. */
export function useOnTheWay() {
  const { api } = useAuth()
  const { current } = useTenant()
  const on = !!current?.features?.includes(NUMBER_TRANSFERS)
  const load = useLoad(async () => (on ? api.get<OnTheWay[]>(`/tenants/${current!.id}/transfers`) : []), [api, current?.id, on])
  const away = useMemo(() => new Set((load.data ?? []).filter((x) => !isOver(x.state)).flatMap((x) => x.numbers)), [load.data])
  return { list: load.data ?? NONE, away, error: load.error, reload: load.reload }
}
const NONE: OnTheWay[] = []
