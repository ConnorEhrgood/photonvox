import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import type { Button, ButtonCan, ButtonGroup, ButtonPerson, Kind, Shape } from '../api/buttons'
import { allSpots, FIRST, KIND_WORDS, KINDS, labelOf, type Names, problemsOf, readNumber, prettyNumber, saysOf, type Shown, type Spot, spotName } from '../lib/buttons'

const SHOWN = 8

/** Somebody by name: type a few letters of the name or the extension, choose with the arrows and Enter, or a click. */
export function PersonPicker({ people, value, onChange, label, invalid, describedBy }: {
  people: ButtonPerson[]; value: string | undefined; onChange: (key: string | undefined) => void; label: string; invalid?: boolean; describedBy?: string
}) {
  const id = useId()
  const chosen = people.find((p) => p.key === value)
  const [text, setText] = useState<string | null>(null)       // null: nobody is typing, the chosen person shows
  const [at, setAt] = useState(0)
  const q = (text ?? '').trim().toLowerCase()
  const found = useMemo(() => people.filter((p) => !q || `${p.name} ${p.extension}`.toLowerCase().includes(q)), [people, q])
  const list = found.slice(0, SHOWN)
  const open = text !== null
  const take = (p: ButtonPerson | undefined) => { if (p && !p.refused) { onChange(p.key); setText(null) } }
  const onKey = (e: KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (open) setAt((i) => Math.min(i + 1, list.length - 1)); else setText('') }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setAt((i) => Math.max(i - 1, 0)) }
    else if (e.key === 'Enter' && open) { e.preventDefault(); take(list[at]) }
    else if (e.key === 'Escape' && open) { e.stopPropagation(); setText(null) }
  }
  return (
    <div className="pb-picker">
      <label className="ph-field">{label}
        <input className="ph-input" role="combobox" aria-expanded={open} aria-controls={`${id}-list`} aria-autocomplete="list" aria-activedescendant={open && list[at] ? `${id}-${at}` : undefined}
          aria-invalid={invalid || undefined} aria-describedby={describedBy} autoComplete="off" placeholder="Name or extension"
          value={text ?? (chosen ? `${chosen.name} (${chosen.extension})` : '')} onFocus={(e) => e.target.select()}
          onChange={(e) => { setText(e.target.value); setAt(0) }} onKeyDown={onKey} onBlur={() => window.setTimeout(() => setText(null), 120)} onClick={() => { if (!open) { setText(''); setAt(0) } }} />
      </label>
      {open && (
        <ul id={`${id}-list`} role="listbox" aria-label={label} className="pb-options">
          {list.map((p, i) => (
            <li key={p.key} id={`${id}-${i}`} role="option" aria-selected={i === at} aria-disabled={!!p.refused || undefined} className={i === at ? 'pb-at' : ''}
              onPointerDown={(e) => { e.preventDefault(); take(p) }}>
              <span>{p.name}</span> <span className="ph-hint">{p.extension}{!p.live && ' · not on the phones yet'}{p.refused && ' · can’t be on a button'}</span>
            </li>
          ))}
          {found.length > SHOWN && <li className="ph-hint pb-more" aria-hidden="true">{found.length - SHOWN} more: type more of the name</li>}
          {found.length === 0 && <li className="ph-hint pb-more">Nobody here is called that.</li>}
        </ul>
      )}
    </div>
  )
}

export interface ButtonFieldsProps {
  spot: Spot
  shape: Shape
  modules: number
  /** This layout's own button here; undefined: the same as in the layouts above. */
  own: Button | undefined
  /** What is there without an own one, and whose it is. Null where there is nothing above (everybody's layout). */
  above: Shown | null
  shown: Record<string, Shown>
  people: ButtonPerson[]
  groups: ButtonGroup[]
  names: Names
  can: ButtonCan
  /** The server's words about this button, from the last try to save it. */
  refused: { field: string; message: string }[]
  onChange: (b: Button | undefined) => void
  onMove: (to: string) => void
}

/** What the chosen button does: the kind, who or what, its label, and where it is. Checked while one types. */
export function ButtonFields({ spot, shape, modules, own, above, shown, people, groups, names, can, refused, onChange, onMove }: ButtonFieldsProps) {
  const id = useId()
  const heading = useRef<HTMLHeadingElement>(null)
  const [typed, setTyped] = useState(false)            // a half-typed number isn't scolded before one has left the field once
  useEffect(() => setTyped(false), [spot.place])
  const b: Button = own ?? shown[spot.place]?.button ?? { kind: 'none' }
  const first = spot.place === FIRST
  const mine = own !== undefined
  const lineFits = spot.area === 'main' && spot.n <= shape.lines
  const choices = KINDS.filter((k) => k !== 'line' || lineFits)
  const set = (patch: Partial<Button>) => onChange({ ...b, ...patch })
  const problems = [...(mine || !above ? problemsOf(b, people, names) : []), ...refused]
  const about = (field: string) => problems.filter((p) => p.field === field && (field !== 'number' || typed || p.message.startsWith('911') || refused.includes(p)))[0]?.message
  const target: 'person' | 'number' = b.number !== undefined && !b.person ? 'number' : 'person'
  const say = (field: string) => { const m = about(field); return m ? <p className="ph-error" id={`${id}-${field}`} role="alert">{m}</p> : null }
  const where = `${spot.side === 'left' ? 'Left' : 'Right'} side, row ${spot.row + 1}${(spot.area === 'main' ? shape.main : spot.area === 'extra' ? shape.extra! : shape.module!).pages > 1 ? `, page ${spot.page + 1}` : ''}`
  const kindOf = (k: Kind): Button => ({ kind: k, ...(b.label && k !== 'none' ? { label: b.label } : {}),
    ...(['watch', 'dial', 'transfer', 'intercom'].includes(k) && b.person ? { person: b.person } : {}), ...(['dial', 'transfer'].includes(k) && b.number ? { number: b.number } : {}),
    ...(k === 'park' ? { slot: b.slot ?? nextSlot(shown) } : {}) })

  return (
    <section className="pb-fields ph-card" aria-labelledby={`${id}-h`}>
      <h2 className="pv-h" id={`${id}-h`} ref={heading} tabIndex={-1}>{spotName(spot)}</h2>
      <p className="ph-hint pb-where">{where}</p>
      {first ? <p>The phone’s own line. It stays here, so that anybody can pick up the phone and dial.</p> : (
        <>
          <label className="ph-field">What it does
            <select className="ph-input" value={mine || !above ? b.kind : 'same'} onChange={(e) => onChange(e.target.value === 'same' ? undefined : kindOf(e.target.value as Kind))}>
              {above && <option value="same">Same as {above.from?.name ?? 'everybody'}: {labelOf(above.button, names) || (above.button.kind === 'line' ? KIND_WORDS.line.name : KIND_WORDS.none.name)}</option>}
              {choices.map((k) => <option key={k} value={k} disabled={k === 'intercom' && !can.intercom}>{KIND_WORDS[k].name}{k === 'intercom' && !can.intercom ? ' (not on this phone system yet)' : ''}</option>)}
            </select>
          </label>
          <p className="ph-hint">{!mine && above && b.kind !== 'none' ? `${saysOf(b, names)}. ` : ''}{KIND_WORDS[b.kind].hint}{b.kind === 'watch' && can.pickup ? ' While their phone rings, a press answers for them.' : ''}</p>
        </>
      )}
      {(mine || !above) && !first && (
        <>
          {(b.kind === 'dial' || b.kind === 'transfer') && (
            <div className="pb-target" role="radiogroup" aria-label="Whom">
              <label className="ph-check"><input type="radio" name={`${id}-t`} checked={target === 'person'} onChange={() => onChange({ kind: b.kind, label: b.label })} /> A colleague</label>
              <label className="ph-check"><input type="radio" name={`${id}-t`} checked={target === 'number'} onChange={() => { setTyped(false); onChange({ kind: b.kind, label: b.label, number: '' }) }} /> A number outside</label>
            </div>
          )}
          {(['watch', 'intercom'].includes(b.kind) || (['dial', 'transfer'].includes(b.kind) && target === 'person')) && (
            <>
              <PersonPicker label="Colleague" people={people} value={b.person} invalid={!!about('person')} describedBy={about('person') ? `${id}-person` : undefined} onChange={(person) => set({ person })} />
              {b.person && !people.some((p) => p.key === b.person) && names[b.person]?.name && <p className="ph-hint">Now: {names[b.person].name}, at another site.</p>}
              {say('person')}
            </>
          )}
          {['dial', 'transfer'].includes(b.kind) && target === 'number' && (
            <>
              <label className="ph-field">Number
                <input className="ph-input" type="tel" inputMode="tel" autoComplete="off" placeholder="724 555 0123" value={prettyNumber(b.number ?? '')} aria-invalid={!!about('number') || undefined} aria-describedby={about('number') ? `${id}-number` : undefined}
                  onChange={(e) => set({ number: e.target.value })} onBlur={() => { setTyped(true); const n = readNumber(b.number ?? ''); if (typeof n === 'string') set({ number: prettyNumber(n) }) }} />
              </label>
              {say('number')}
            </>
          )}
          {b.kind === 'park' && (
            <>
              <label className="ph-field">Place
                <input className="ph-input pb-slot" type="number" min={1} max={can.parks} value={b.slot ?? ''} aria-invalid={!!about('slot') || undefined} aria-describedby={about('slot') ? `${id}-slot` : undefined}
                  onChange={(e) => set({ slot: e.target.value === '' ? undefined : Number(e.target.value) })} />
              </label>
              {say('slot')}
              {can.taken_over && <p className="ph-hint">This phone system was set up before PhotonVox. Try parking a call from a phone once before you give everybody this button.</p>}
            </>
          )}
          {b.kind === 'page' && (
            <>
              <label className="ph-field">Paging group
                <select className="ph-input" value={b.group ?? ''} aria-invalid={!!about('group') || undefined} aria-describedby={about('group') ? `${id}-group` : undefined} onChange={(e) => set({ group: e.target.value || undefined })}>
                  <option value="">Choose a group…</option>
                  {groups.map((g) => <option key={g.key} value={g.key}>{g.name} ({g.extension}){g.live ? '' : ', not on the phones yet'}</option>)}
                  {b.group && !groups.some((g) => g.key === b.group) && <option value={b.group}>{names[b.group]?.name || 'A group that is gone'}</option>}
                </select>
              </label>
              {groups.length === 0 && <p className="ph-hint">There is no paging group yet. Photon can set one up.</p>}
              {say('group')}
            </>
          )}
          {b.kind !== 'none' && (
            <>
              <label className="ph-field">Label on the phone
                <input className="ph-input" maxLength={can.label} value={b.label ?? ''} placeholder={labelOf({ ...b, label: '' }, names)} aria-invalid={!!about('label') || undefined}
                  aria-describedby={`${id}-label-hint${about('label') ? ` ${id}-label` : ''}`} onChange={(e) => set({ label: e.target.value })} />
              </label>
              <p className="ph-hint" id={`${id}-label-hint`}>Leave it empty and it follows the name. Short ones read best: a phone’s screen cuts off long ones.</p>
              {say('label')}
            </>
          )}
          {say('')}
        </>
      )}
      {!first && (
        <div className="pb-place">
          <label className="ph-field">Change places with
            <select className="ph-input" value="" onChange={(e) => e.target.value && onMove(e.target.value)}>
              <option value="">Choose a button…</option>
              {allSpots(shape, modules).filter((s) => s.place !== FIRST && s.place !== spot.place).map((s) => (
                <option key={s.place} value={s.place}>{spotName(s)}: {shown[s.place] ? labelOf(shown[s.place].button, names) || 'empty' : 'empty'}</option>
              ))}
            </select>
          </label>
        </div>
      )}
    </section>
  )
}

/** The first parking place no button has yet. */
export function nextSlot(shown: Record<string, Shown>): number {
  const used = new Set(Object.values(shown).map((s) => (s.button.kind === 'park' ? s.button.slot : 0)))
  let n = 1
  while (used.has(n)) n++
  return n
}
