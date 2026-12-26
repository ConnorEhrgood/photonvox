import { useEffect, useMemo, useState } from 'react'
import type { Button, ButtonCan, ButtonGroup, ButtonPerson, ButtonProblem, Layout, Shape } from '../api/buttons'
import { allSpots, changePlaces, labelOf, type Layer, merge, modulesIn, type Names, problemsOf, same, saysOf, spotName } from '../lib/buttons'
import { ButtonFields } from './ButtonFields'
import { PhonePicture, type KeyView } from './PhonePicture'

export interface ButtonsEditorProps {
  shape: Shape
  /** The layouts this one builds on, the one that wins last; and this one, as it is being worked on. */
  above: Layer[]
  layer: Layer
  saved: Layout
  people: ButtonPerson[]
  groups: ButtonGroup[]
  names: Names
  can: ButtonCan
  refused: ButtonProblem[]
  editable: boolean
  onChange: (layout: Layout) => void
}

/** The phone, the button that is chosen, and what it does. Everything stays on the page until it is saved. */
export function ButtonsEditor({ shape, above, layer, saved, people, groups, names, can, refused, editable, onChange }: ButtonsEditorProps) {
  const [selected, setSelected] = useState<string>('2')
  const [news, setNews] = useState('')
  const [added, setAdded] = useState(0)
  const all = useMemo(() => [...above, layer], [above, layer])
  const shown = useMemo(() => merge(all), [all])
  const without = useMemo(() => merge(above), [above])
  const modules = Math.min(shape.modules, Math.max(added, modulesIn(all.map((l) => l.layout))))
  const spots = useMemo(() => allSpots(shape, modules), [shape, modules])
  const spot = spots.find((s) => s.place === selected) ?? spots[1] ?? spots[0]
  // The server's first word about a button brings one to it.
  const wrong = refused.find((p) => spots.some((s) => s.place === p.place))?.place
  useEffect(() => { if (wrong) setSelected(wrong) }, [wrong])

  const keys: Record<string, KeyView> = Object.fromEntries(spots.map(({ place }) => {
    const s = shown[place]
    const b: Button = s?.button ?? { kind: 'none' }
    const mine = layer.layout[place] !== undefined
    return [place, {
      kind: b.kind, label: labelOf(b, names), says: saysOf(b, names), from: s?.from && !mine ? s.from.name : undefined, changed: !same(layer.layout[place], saved[place]),
      problem: refused.some((p) => p.place === place) || (mine && problemsOf(b, people, names).length > 0),
    }]
  }))
  const move = (a: string, b: string) => {
    const next = changePlaces(layer.layout, shown, a, b, shape)
    if (next === layer.layout) return
    const at = (p: string) => spotName(spots.find((s) => s.place === p)!)
    setNews(`${labelOf(shown[a]?.button ?? { kind: 'none' }, names) || 'An empty button'} is ${at(b).toLowerCase()} now.`)
    onChange(next)
    setSelected(b)
  }
  const change = (b: Button | undefined) => {
    const next = { ...layer.layout }
    if (b === undefined) delete next[spot.place]
    else next[spot.place] = b
    onChange(next)
  }
  const overlooked = Object.keys(shown).filter((p) => shown[p].button.kind !== 'none' && !allSpots(shape, shape.modules).some((s) => s.place === p)).length

  return (
    <div className="pb-editor">
      <div className="pb-stage">
        <PhonePicture shape={shape} keys={keys} modules={modules} selected={spot.place} onSelect={setSelected} onMove={editable ? move : undefined} title={`A ${shape.model} with its buttons`} />
        <p className="ph-sr-only" role="status" aria-live="polite">{news}</p>
        {editable && <p className="ph-hint pb-how"><span className="pb-mouse">Click a button to change it. Drag it onto another to change places, or press Alt and an arrow.</span><span className="pb-finger">Tap a button to change it. Hold it, then drag it onto another to change places.</span></p>}
        {shape.modules > 0 && editable && (
          <label className="pb-modules">Side modules ({shape.module_name})
            <select className="ph-input" value={modules} onChange={(e) => setAdded(Number(e.target.value))}>
              {Array.from({ length: shape.modules + 1 }, (_, i) => <option key={i} value={i} disabled={i < modulesIn(all.map((l) => l.layout))}>{i === 0 ? 'None' : i}</option>)}
            </select>
          </label>
        )}
        {overlooked > 0 && <p className="ph-hint">{overlooked === 1 ? 'One button of these layouts has' : `${overlooked} buttons of these layouts have`} no place on a {shape.model}. Bigger phones show {overlooked === 1 ? 'it' : 'them'}.</p>}
      </div>
      {editable
        ? <ButtonFields key={`${layer.scope}|${layer.ref}|${spot.place}`} spot={spot} shape={shape} modules={modules} own={layer.layout[spot.place]} above={above.length ? without[spot.place] ?? { button: { kind: 'none' }, from: null } : null} shown={shown}
            people={people} groups={groups} names={names} can={can} refused={refused.filter((p) => p.place === spot.place)} onChange={change} onMove={(to) => move(spot.place, to)} />
        : <section className="pb-fields ph-card"><h2 className="pv-h">{spotName(spot)}</h2><p>{saysOf(shown[spot.place]?.button ?? { kind: 'none' }, names)}</p></section>}
    </div>
  )
}
