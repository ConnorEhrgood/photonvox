// The buttons on desk phones, as the API returns them (api/app/routes/buttons.py; docs/PHONE-BUTTONS.md).

export type Kind = 'line' | 'dial' | 'watch' | 'park' | 'voicemail' | 'transfer' | 'page' | 'intercom' | 'none'
/** What one button does. Only what somebody set is there: no label means "the name of whoever it is". */
export interface Button { kind: Kind; label?: string; person?: string; number?: string; group?: string; slot?: number }
/** Place ("1", "e2", "m1.40") to button. A place that isn't there is the same as in the layouts above. */
export type Layout = Record<string, Button>
export type LayoutScope = 'org' | 'site' | 'model' | 'person'

export interface Block { left: number; right: number; pages: number; paper: boolean }
export interface Shape {
  vendor: string; model: string; main: Block; lines: number; screen: 'color' | 'mono' | 'touch'
  extra: Block | null; module: Block | null; modules: number; module_name: string; used?: boolean
}

export interface SavedLayout { number: number; buttons: Layout; at: string | null; by: string }
export interface LayerView extends SavedLayout { scope: LayoutScope; ref: string }
export interface Named { name: string; extension: string }
export interface ButtonPerson extends Named { key: string; site_id: string; live: boolean; private: boolean; own?: number; refused: string }
export interface ButtonGroup extends Named { key: string; live: boolean }
export interface ButtonCan { pickup: boolean; intercom: boolean; taken_over: boolean; parks: number; label: number }

export interface ButtonsOverview {
  layouts: LayerView[]; sites: { id: string; name: string; can_edit: boolean }[]; people: ButtonPerson[]; groups: ButtonGroup[]
  /** People and groups the shown layouts name that aren't in the lists: at a site one doesn't look after, or gone (no name). */
  elsewhere: Record<string, Named>
  shapes: Shape[]; can: ButtonCan; can_edit_all: boolean; own_buttons: boolean
}
export interface LayoutDetail extends LayerView { elsewhere: Record<string, Named>; versions: (SavedLayout & { note: string })[] }

export interface ButtonProblem { place: string; field: string; code: string; message: string }
export type PhoneState = '' | 'waiting' | 'sent' | 'done' | 'failed' | 'stopped'
export interface ButtonPhone {
  /** `grandstream` unless it says otherwise. A `yealink` fetches its settings itself. */
  vendor?: string
  id: string; mac: string; model: string; site_id: string; online: boolean; user: { key: string; name: string; extension: string } | null
  refused: { code: string; detail: string } | null
  /** What it would get now, as a fingerprint: sent back with "put it on", so that nobody confirms something they didn't see. */
  digest: string
  state: PhoneState; why: string; words: string; known: boolean; differs: boolean; at: string | null; by: string; offer: boolean; can_put: boolean; problems: ButtonProblem[]
}
export interface PhoneKey { place: string; area: 'main' | 'extra' | 'module'; module: number; n: number; kind: Kind; value: string; label: string; scope: '' | LayoutScope }
export interface ButtonPhoneDetail extends ButtonPhone { keys: PhoneKey[]; shape: Shape | null }
export interface PutOnAnswer { phones: { id: string; ok: boolean; code: string; detail: string }[] }

export interface MyLineButtons extends SavedLayout {
  person: string; name: string; extension: string; site_id: string; above: LayerView[]; elsewhere: Record<string, Named>; phones: ButtonPhone[]
}
export interface MyButtonsView { allowed: boolean; lines: MyLineButtons[]; people?: ButtonPerson[]; groups?: ButtonGroup[]; shapes?: Shape[]; can?: ButtonCan }
