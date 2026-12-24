// Yealink phones (docs/YEALINK.md; api/app/routes/yealink.py).

/** One phone of a list, as the API judged it: `ok`, or why it can't be added. `address`: where a 911 call from it would send help. `was_here`: it was removed
 *  at this site lately and still looks at its old address, so it can come over by itself if somebody says that it may. */
export interface YealinkChecked { mac: string; serial: string; model: string; name: string; extension: string; address?: string; was_here?: boolean; ok: boolean; code: string; detail: string; warnings: string[] }
/** POST /tenants/{id}/yealink/phones with `check`: what is wrong, and nothing is added. */
export interface YealinkCheck { ok: boolean; rows: YealinkChecked[]; address: string }
/** POST …/yealink/phones/{id}/address: what to type into the phone's own page. */
export interface YealinkAddress { url: string; username: string; password: string; admin_password: string }
export type MoveState = 'waiting' | 'told' | 'here' | 'working'
/** GET …/yealink/move: the site's address for the provider its phones come from, and how far each phone has got. The three parts of the address are only in the
 *  answer that opened it. `networks`: the internet addresses it answers; none while nobody named one and no phone has asked. */
export interface YealinkMove {
  open: boolean; until: string | null; networks: string[]
  phones: { id: string; mac: string; model: string; name: string; extension: string; state: MoveState }[]
  url?: string; username?: string; password?: string
}
/** What a Yealink phone's card says besides (`PhoneCard.yealink`). `redirect`: how it stands with Yealink's redirect service, in words in `redirect_words`. */
export interface YealinkFacts {
  last_at: string | null; firmware: string
  redirect: '' | 'registered' | 'waiting' | 'refused' | 'no_account' | 'no_serial' | 'not_confirmed'
  redirect_words: string
  /** Something to know before the phone is ever reset (its firmware is too old for the redirect service), or ''. */
  note: string
}
