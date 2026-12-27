// Moving numbers in from another provider (docs/PORTING.md, "API"). Photon staff only, except `OnTheWay`, which is a customer's own. While the API's NUMBER_TRANSFERS is off,
// every route answers 404 and /me names the feature nowhere.

/** What /me calls it: in a member of staff's `features`, and in those of each customer's `tenants`. */
export const NUMBER_TRANSFERS = 'number_transfers'

export type TransferState = 'draft' | 'waiting' | 'attention' | 'confirmed' | 'moving' | 'done' | 'canceling' | 'canceled'

/** Whether a number can be moved, and Telnyx's reason when it can't. */
export interface NumberCheck { number: string; portable: boolean; reason?: string | null }

/** What is stored of an account number or a PIN: never the thing itself. */
export interface Stored { set: boolean; ends_in?: string }          // no `ends_in` for a short one
export interface HolderAddress { street: string; unit: string; city: string; state: string; zip: string }
/** The old provider's record, as staff typed it. */
export interface Holder { name: string; signer: string; billing_number: string; account_number: Stored; pin: Stored; address: HolderAddress }
/** What the old provider answered about the account, where it answers: whatever of it came. */
export type RecordHolder = Partial<Omit<Holder, 'pin' | 'address'>> & { address?: Partial<HolderAddress> | null }
/** `rest`: what happens to the account's other numbers when only some move. */
export interface TransferScope { type: 'full' | 'partial' | null; rest: 'keep' | 'disconnect' | null; new_billing_number: string | null }
/** `numbers`: the others on that account. */
export interface ProviderRecord { state: 'none' | 'asked' | 'got' | 'failed'; asked_at: string | null; detail: string; provider?: string; numbers?: string[]; holder: RecordHolder | null }

export interface Paper { name: string; size: number; signed_on?: string | null; uploaded_at: string; too_old_on?: string | null }
export type PaperKind = 'letter' | 'bill'

/** Something Telnyx or the old provider refused. `fix`: our own field to correct (`holder.name`), `paper`: the paper; neither: the text alone. */
export interface TransferProblem { code: string; text: string; fix: string | null; paper: PaperKind | null; ends_on?: string | null }
export interface TransferOrder { id: string; state: TransferState; telnyx_status: string; support_key: string; count: number; confirmed?: string | null; problems: TransferProblem[] }

/** `confirmed`: once every order has its day, the first of them. */
export interface TransferDay { wished: string | null; confirmed: string | null; change_until?: string | null; cancel_until?: string | null }

export interface Transfer {
  id: string
  /** Another word after each change that staff save: sent back as `based_on`, it keeps one person's save from going over another's. */
  version: string
  tenant_id: string; organization: string; state: TransferState; note: string
  created_at: string; created_by: string; submitted_at: string | null; checked_at: string | null; error: string
  /** When Telnyx ends it by itself: a draft nobody sent, a refusal nobody corrected. */
  ends_on?: string | null
  numbers: { number: string; state: TransferState; order_id: string | null }[]
  holder: Holder
  scope: TransferScope
  record: ProviderRecord
  papers: Record<PaperKind, Paper | null>
  day: TransferDay
  orders: TransferOrder[]
  missing: { what: string; text: string }[]
  checklist: { key: string; ok: boolean; text: string; link?: string | null }[]
  comments: { at: string; from: string; text: string }[]
  can: { edit: boolean; edit_day: boolean; submit: boolean; cancel: boolean; why_not_submit?: string | null; why_not_cancel?: string | null }
}

/** A day Telnyx offers: the numbers move between `from` and `to`. */
export interface OfferedDay { day: string; from: string; to: string }

/** A line of the list; `canceled`: how many of its numbers stay with the old provider; `day`: the first one that is confirmed, be it for a part only; `code` and `text`: the first
 *  problem of one that needs attention (without a code, the text is PhotonVox's own). */
export interface TransferRow {
  id: string; tenant_id: string; organization: string; state: TransferState; count: number; first_number: string; canceled: number; day: string | null; wished?: string | null
  created_at: string; checked_at: string | null; code?: string | null; text?: string | null
}

/** A customer's own numbers that move together (GET /tenants/{id}/transfers): on their way, or over for less than 30 days. `day`: only once it is confirmed. */
export interface OnTheWay { numbers: string[]; state: TransferState; day: string | null }
