import type { Site } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { useLoad } from './useLoad'

/** Where Photon's customers are. A time is never shown without its zone's name, so it is right for a customer somewhere else too. */
export const PHOTON_ZONE = 'America/New_York'

/** A customer's time zone, for Photon staff: their first site's where this person may see the organization, else Photon's own (the transfer itself doesn't say it). */
export function useZone(tenant: string | undefined): string {
  const { api, me } = useAuth()
  const mine = !!tenant && !!me?.tenants.some((t) => t.id === tenant)
  const sites = useLoad(async () => (mine ? api.get<Site[]>(`/tenants/${tenant}/sites`).catch(() => null) : null), [api, tenant, mine])
  return sites.data?.[0]?.timezone || PHOTON_ZONE
}
