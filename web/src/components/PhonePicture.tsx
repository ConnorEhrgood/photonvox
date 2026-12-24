import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { flushSync } from 'react-dom'
import type { Kind, Shape } from '../api/buttons'
import { FIRST, spotName, spotsOn, type Spot } from '../lib/buttons'
import '../phoneButtons.css'

/** What one key shows: `label` on the phone's screen (or its strip of paper), `says` in words for who can't see the picture, `from` whose layout it comes from when it isn't this one's own. */
export interface KeyView { kind: Kind; label: string; says: string; from?: string; changed?: boolean; problem?: boolean }

export interface PhonePictureProps {
  shape: Shape
  keys: Record<string, KeyView>
  modules: number
  /** Without it the picture is only to look at. */
  selected?: string | null
  onSelect?: (place: string) => void
  /** Two buttons change places. */
  onMove?: (from: string, to: string) => void
  title: string
}

const EMPTY: KeyView = { kind: 'none', label: '', says: 'Nothing' }
const LONG_PRESS_MS = 320
const MOVED_PX = 6
const TURN_MS = 450           // held over a page's number, a dragged button turns the page

/** A desk phone with its real buttons, drawn from its shape (api/app/buttons/shapes.py): the keys beside the screen, page by page, the second block some phones have below, and side modules.
 *  Every key is a button on the page too: arrows go from key to key, Page Up and Page Down turn the page, Alt and an arrow moves the button. Or drag it onto another. */
export function PhonePicture({ shape, keys, modules, selected, onSelect, onMove, title }: PhonePictureProps) {
  const [pages, setPages] = useState<Record<string, number>>({})
  const [focus, setFocus] = useState(FIRST)
  const root = useRef<HTMLDivElement>(null)
  const page = (block: string) => pages[block] ?? 0
  const turn = useCallback((block: string, to: number) => setPages((p) => ({ ...p, [block]: to })), [])
  const drag = useDrag(root, onMove, turn)

  const blocks: { id: string; area: Spot['area']; module: number; pages: number; name: string }[] = [
    { id: 'main', area: 'main', module: 0, pages: shape.main.pages, name: 'Buttons beside the screen' },
    ...(shape.extra ? [{ id: 'extra', area: 'extra' as const, module: 0, pages: shape.extra.pages, name: 'Lower buttons' }] : []),
    ...Array.from({ length: Math.min(modules, shape.modules) }, (_, i) => ({ id: `m${i + 1}`, area: 'module' as const, module: i + 1, pages: shape.module?.pages ?? 1, name: `Side module ${i + 1} (${shape.module_name})` })),
  ]
  const on = (b: (typeof blocks)[number]) => spotsOn(shape, b.area, b.module, Math.min(page(b.id), b.pages - 1))

  // The button that is chosen, or was moved, is on the page one looks at.
  const blockOf = (place: string) => (place.startsWith('m') ? place.split('.')[0] : place.startsWith('e') ? 'extra' : 'main')
  const goTo = useCallback((place: string) => {
    const id = blockOf(place)
    const block = id === 'main' ? shape.main : id === 'extra' ? shape.extra : shape.module
    if (!block) return
    const n = Number(place.replace(/^m\d\.|^e/, ''))
    turn(id, Math.floor((n - 1) / (block.left + block.right)))
    setFocus(place)
  }, [shape, turn])
  useEffect(() => { if (selected) goTo(selected) }, [selected, goTo])

  const focusOn = (place: string) => {
    flushSync(() => goTo(place))            // its page is there before the next key is pressed
    root.current?.querySelector<HTMLElement>(`[data-place="${place}"]`)?.focus()
  }

  const onKey = (e: KeyboardEvent, b: (typeof blocks)[number], s: Spot) => {
    const block = b.area === 'main' ? shape.main : b.area === 'extra' ? shape.extra! : shape.module!
    const all = Array.from({ length: b.pages }, (_, p) => spotsOn(shape, b.area, b.module, p))
    const here = all[s.page]
    const at = here.findIndex((x) => x.place === s.place)
    const rows = (side: Spot['side']) => here.filter((x) => x.side === side)
    let to: Spot | undefined
    if (e.key === 'ArrowDown') to = rows(s.side)[s.row + 1] ?? (e.altKey ? undefined : all[s.page + 1]?.find((x) => x.side === s.side))
    else if (e.key === 'ArrowUp') to = rows(s.side)[s.row - 1] ?? (e.altKey ? undefined : all[s.page - 1]?.filter((x) => x.side === s.side).at(-1))
    else if (e.key === 'ArrowRight' && s.side === 'left') to = rows('right')[Math.min(s.row, block.right - 1)]
    else if (e.key === 'ArrowLeft' && s.side === 'right') to = rows('left')[Math.min(s.row, block.left - 1)]
    else if (e.key === 'PageDown') to = all[s.page + 1]?.[at]
    else if (e.key === 'PageUp') to = all[s.page - 1]?.[at]
    else if (e.key === 'Home') to = here[0]
    else if (e.key === 'End') to = here.at(-1)
    else return
    e.preventDefault()
    if (!to || to.place === s.place) return
    if (e.altKey && onMove) onMove(s.place, to.place)
    focusOn(to.place)
  }

  const shownPlaces = blocks.flatMap((b) => on(b).map((s) => s.place))
  const tabStop = shownPlaces.includes(focus) ? focus : shownPlaces[0]

  const key = (b: (typeof blocks)[number], s: Spot) => {
    const v = keys[s.place] ?? EMPTY
    const parts = [`${spotName(s)}: ${v.says}`, v.label && !v.says.includes(v.label) ? `labeled ${v.label}` : '', v.from ? `same as ${v.from}` : '', v.changed ? 'not saved yet' : '', v.problem ? 'needs attention' : '']
    const className = ['pb-key', `pb-${s.side}`, `pb-is-${v.kind}`, v.from ? 'pb-inherited' : '', v.changed ? 'pb-changed' : '', v.problem ? 'pb-problem' : '', drag.over === s.place ? 'pb-over' : '', drag.from === s.place ? 'pb-lifted' : ''].filter(Boolean).join(' ')
    const inside = (
      <>
        <span className="pb-cap" aria-hidden="true"><i /></span>
        <span className="pb-label" aria-hidden="true">
          <span className="pb-text">{v.kind === 'none' ? '' : v.label || (v.kind === 'line' ? 'Line' : '')}</span>
          {v.problem ? <span className="pb-mark">!</span> : v.changed ? <span className="pb-dot" /> : null}
        </span>
      </>
    )
    if (!onSelect) return <li key={s.place} className={className}><span className="ph-sr-only">{parts.filter(Boolean).join(', ')}</span>{inside}</li>
    return (
      <button key={s.place} type="button" className={className} data-place={s.place} aria-label={parts.filter(Boolean).join(', ')} aria-pressed={selected === s.place} tabIndex={tabStop === s.place ? 0 : -1}
        onFocus={() => setFocus(s.place)} onKeyDown={(e) => onKey(e, b, s)} onClick={() => { if (!drag.justMoved()) onSelect(s.place) }}
        onPointerDown={onMove && s.place !== FIRST ? (e) => drag.start(e, s.place, v.label || v.says) : undefined}>{inside}</button>
    )
  }
  const Side = onSelect ? 'div' : 'ul'
  const keysOf = (b: (typeof blocks)[number]) => (
    <div className="pb-keys" role="group" aria-label={`${b.name}${b.pages > 1 ? `, page ${page(b.id) + 1} of ${b.pages}` : ''}`}>
      {(['left', 'right'] as const).map((side) => { const s = on(b).filter((x) => x.side === side); return s.length > 0 && <Side key={side} className={`pb-side pb-side-${side}`}>{s.map((x) => key(b, x))}</Side> })}
    </div>
  )
  const pager = (b: (typeof blocks)[number]) => b.pages > 1 && (
    <div className="pb-pages" role="group" aria-label={`Pages: ${b.name.toLowerCase()}`}>
      {Array.from({ length: b.pages }, (_, p) => (
        <button key={p} type="button" className="pb-page" data-block={b.id} data-page={p} aria-pressed={page(b.id) === p} aria-label={`Page ${p + 1}`} onClick={() => turn(b.id, p)}>
          {p + 1}{hasSomething(shape, b, p, keys) && <i aria-hidden="true" />}
        </button>
      ))}
    </div>
  )

  const [main, ...rest] = blocks
  const extra = rest.find((b) => b.area === 'extra')
  return (
    <figure className="pb-figure" ref={root}>
      <figcaption className="ph-sr-only">{title}</figcaption>
      <div className={`pb-phone pb-${shape.screen}${shape.main.right ? '' : ' pb-one-side'}`} data-rows={shape.main.left}>
        <div className="pb-handset" aria-hidden="true"><span /></div>
        <div className="pb-body">
          <div className="pb-head">
            {keysOf(main)}
            <div className="pb-screen-foot">{pager(main)}</div>
            <div className="pb-soft" aria-hidden="true">{Array.from({ length: shape.screen === 'touch' ? 0 : shape.main.left >= 7 ? 6 : shape.main.left >= 5 ? 5 : 4 }, (_, i) => <i key={i} />)}</div>
          </div>
          <div className="pb-lower">
            <div className="pb-pad" aria-hidden="true">{['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'].map((d) => <i key={d}>{d}</i>)}</div>
            {extra
              ? <div className={`pb-extra${shape.extra?.paper ? ' pb-paper' : ''}`}>{keysOf(extra)}{pager(extra)}</div>
              : <div className="pb-round" aria-hidden="true"><i /></div>}
          </div>
        </div>
      </div>
      {blocks.filter((b) => b.area === 'module').map((b) => (
        <div key={b.id} className="pb-module"><p className="pb-module-name">{b.name}</p>{keysOf(b)}{pager(b)}</div>
      ))}
      {drag.ghost && <span className="pb-ghost" style={{ left: drag.ghost.x, top: drag.ghost.y }} aria-hidden="true">{drag.ghost.label}</span>}
    </figure>
  )
}

const hasSomething = (shape: Shape, b: { area: Spot['area']; module: number }, p: number, keys: Record<string, KeyView>) =>
  spotsOn(shape, b.area, b.module, p).some((s) => s.place !== FIRST && (keys[s.place]?.kind ?? 'none') !== 'none')

interface Ghost { x: number; y: number; label: string }

/** Dragging a key onto another, with a mouse at once and with a finger after a short hold, so that a swipe still scrolls the page. */
function useDrag(root: React.RefObject<HTMLElement | null>, onMove: PhonePictureProps['onMove'], turn: (block: string, page: number) => void) {
  const [from, setFrom] = useState<string | null>(null)
  const [over, setOver] = useState<string | null>(null)
  const [ghost, setGhost] = useState<Ghost | null>(null)
  const moved = useRef(0)
  const stop = useRef<() => void>(() => {})
  useEffect(() => () => stop.current(), [])

  const start = (e: ReactPointerEvent, place: string, label: string) => {
    if (e.button !== 0 || !onMove) return
    stop.current()
    const at = { x: e.clientX, y: e.clientY }
    const touch = e.pointerType === 'touch'
    let lifted = false
    let target: string | null = null
    let turning: { key: string; timer: number } | null = null
    const lift = () => { lifted = true; setFrom(place); setGhost({ ...at, label }) }
    const hold = touch ? window.setTimeout(lift, LONG_PRESS_MS) : 0
    const dropTurn = () => { if (turning) window.clearTimeout(turning.timer); turning = null }

    const move = (ev: PointerEvent) => {
      const far = Math.hypot(ev.clientX - at.x, ev.clientY - at.y) > MOVED_PX
      if (!lifted) {
        if (touch) { if (far) end() } else if (far) lift()
        if (!lifted) return
      }
      setGhost({ x: ev.clientX, y: ev.clientY, label })
      const el = document.elementFromPoint(ev.clientX, ev.clientY)?.closest<HTMLElement>('[data-place], [data-page]')
      const inside = el && root.current?.contains(el) ? el : null
      target = inside?.dataset.place && inside.dataset.place !== FIRST && inside.dataset.place !== place ? inside.dataset.place : null
      setOver(target)
      const k = inside?.dataset.page ? `${inside.dataset.block}/${inside.dataset.page}` : ''
      if (k !== (turning?.key ?? '')) {
        dropTurn()
        if (k && inside) turning = { key: k, timer: window.setTimeout(() => turn(inside.dataset.block!, Number(inside.dataset.page)), TURN_MS) }
      }
    }
    const still = (ev: TouchEvent) => { if (lifted) ev.preventDefault() }       // the page doesn't scroll under a button that is being carried
    const up = () => {
      if (lifted) {
        moved.current = Date.now()
        if (target) onMove(place, target)
      }
      end()
    }
    const cancel = (ev: globalThis.KeyboardEvent) => { if (ev.key === 'Escape') end() }
    const end = () => {
      window.clearTimeout(hold); dropTurn()
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', end)
      window.removeEventListener('touchmove', still); window.removeEventListener('keydown', cancel)
      setFrom(null); setOver(null); setGhost(null)
      stop.current = () => {}
    }
    stop.current = end
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', end)
    window.addEventListener('touchmove', still, { passive: false }); window.addEventListener('keydown', cancel)
  }
  /** The click that ends a drag isn't a choice. */
  const justMoved = () => Date.now() - moved.current < 250
  return { start, from, over, ghost, justMoved }
}
