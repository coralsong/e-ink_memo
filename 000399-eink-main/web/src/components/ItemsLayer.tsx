import { X } from 'lucide-react'
import { useRef, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import {
  boxOf,
  FONT_FAMILY,
  FONT_WEIGHT,
  LINE_HEIGHT,
  TEXT_PADDING,
  TEXT_PLACEHOLDER,
  type Box,
  type Item,
} from '../lib/canvas'

type Corner = 'nw' | 'ne' | 'sw' | 'se'
const CORNERS: Corner[] = ['nw', 'ne', 'sw', 'se']
const MIN_SIZE = 16 // canvas units

type Drag = {
  id: string
  corner: Corner | null // null = move
  startX: number
  startY: number
  start: Item
  startBox: Box
  wasSelected: boolean
  moved: boolean
}

type Props = {
  items: Item[]
  scale: number
  interactive: boolean
  selectedId: string | null
  editingId: string | null
  onChange: (id: string, patch: Partial<Item>) => void
  onSelect: (id: string | null) => void
  onEdit: (id: string | null) => void
  onDelete: (id: string) => void
  children?: ReactNode // layers drawn above items but below the selection box
}

/** Images and text, each movable and resizable (aspect locked) with a bounding box. */
export function ItemsLayer({ items, scale, interactive, selectedId, editingId, onChange, onSelect, onEdit, onDelete, children }: Props) {
  const drag = useRef<Drag | null>(null)

  function begin(e: ReactPointerEvent, item: Item, corner: Corner | null) {
    if (!interactive || editingId === item.id) return
    e.stopPropagation()
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = {
      id: item.id,
      corner,
      startX: e.clientX,
      startY: e.clientY,
      start: item,
      startBox: boxOf(item),
      wasSelected: selectedId === item.id,
      moved: false,
    }
    onSelect(item.id)
  }

  function move(e: ReactPointerEvent) {
    const d = drag.current
    if (!d) return
    const dx = (e.clientX - d.startX) / scale
    const dy = (e.clientY - d.startY) / scale
    if (!d.moved && Math.hypot(dx, dy) * scale < 3) return
    d.moved = true
    const b = d.startBox

    if (!d.corner) return onChange(d.id, { x: d.start.x + dx, y: d.start.y + dy })

    // Resize around the opposite corner, keeping the aspect ratio.
    const west = d.corner.includes('w')
    const north = d.corner.includes('n')
    const anchorX = west ? b.x + b.w : b.x
    const anchorY = north ? b.y + b.h : b.y
    const cornerX = (west ? b.x : b.x + b.w) + dx
    const cornerY = (north ? b.y : b.y + b.h) + dy
    const aspect = b.w / b.h
    const minW = Math.max(MIN_SIZE, MIN_SIZE * aspect)
    const w = Math.max(minW, Math.abs(cornerX - anchorX), Math.abs(cornerY - anchorY) * aspect)
    const h = w / aspect
    const x = west ? anchorX - w : anchorX
    const y = north ? anchorY - h : anchorY

    if (d.start.kind === 'image') onChange(d.id, { x, y, w, h })
    else onChange(d.id, { x, y, fontSize: (d.start.fontSize * w) / b.w })
  }

  function end() {
    const d = drag.current
    drag.current = null
    // Tapping text that is already selected starts editing it.
    if (d && !d.moved && !d.corner && d.wasSelected && d.start.kind === 'text') onEdit(d.id)
  }

  const selected = items.find((i) => i.id === selectedId)

  return (
    <div className="absolute inset-0" style={{ pointerEvents: interactive ? 'auto' : 'none' }}>
      <div className="absolute inset-0 overflow-hidden rounded-xl">
      {items.map((item) => {
        const box = boxOf(item)
        const style = {
          left: box.x * scale,
          top: box.y * scale,
          width: box.w * scale,
          height: box.h * scale,
        }
        if (item.kind === 'image') {
          return (
            <img
              key={item.id}
              src={item.src}
              alt=""
              draggable={false}
              className="absolute touch-none"
              style={{ ...style, cursor: interactive ? 'move' : undefined }}
              onPointerDown={(e) => begin(e, item, null)}
              onPointerMove={move}
              onPointerUp={end}
              onPointerCancel={end}
            />
          )
        }
        const textStyle = {
          fontFamily: FONT_FAMILY,
          fontWeight: FONT_WEIGHT,
          fontSize: item.fontSize * scale,
          lineHeight: LINE_HEIGHT,
          padding: item.fontSize * TEXT_PADDING * scale,
          color: item.color,
        }
        if (item.id === editingId) {
          return (
            <textarea
              key={item.id}
              autoFocus
              value={item.text}
              placeholder={TEXT_PLACEHOLDER}
              spellCheck={false}
              wrap="off"
              className="absolute resize-none overflow-hidden bg-transparent whitespace-pre outline-none placeholder:text-stone-400"
              style={{ ...style, ...textStyle, width: style.width + item.fontSize * scale }}
              onFocus={(e) => e.currentTarget.setSelectionRange(item.text.length, item.text.length)}
              onChange={(e) => onChange(item.id, { text: e.target.value })}
              onBlur={() => onEdit(null)}
              onPointerDown={(e) => e.stopPropagation()}
              onKeyDown={(e) => e.key === 'Escape' && e.currentTarget.blur()}
            />
          )
        }
        return (
          <div
            key={item.id}
            className="absolute touch-none whitespace-pre"
            style={{ ...style, ...textStyle, cursor: interactive ? 'move' : undefined }}
            onPointerDown={(e) => begin(e, item, null)}
            onPointerMove={move}
            onPointerUp={end}
            onPointerCancel={end}
            onDoubleClick={() => interactive && onEdit(item.id)}
          >
            {item.text}
          </div>
        )
      })}
      {children}
      </div>

      {interactive && selected && <Selection item={selected} scale={scale} editing={editingId === selected.id} begin={begin} move={move} end={end} onDelete={onDelete} />}
    </div>
  )
}

type SelectionProps = {
  item: Item
  scale: number
  editing: boolean
  begin: (e: ReactPointerEvent, item: Item, corner: Corner | null) => void
  move: (e: ReactPointerEvent) => void
  end: () => void
  onDelete: (id: string) => void
}

function Selection({ item, scale, editing, begin, move, end, onDelete }: SelectionProps) {
  const box = boxOf(item)
  return (
    <div
      className="pointer-events-none absolute outline-2 outline-sky-500"
      style={{ left: box.x * scale, top: box.y * scale, width: box.w * scale, height: box.h * scale }}
    >
      {!editing &&
        CORNERS.map((corner) => (
          <div
            key={corner}
            className="pointer-events-auto absolute flex size-7 touch-none items-center justify-center"
            style={{
              left: corner.includes('w') ? -14 : undefined,
              right: corner.includes('e') ? -14 : undefined,
              top: corner.includes('n') ? -14 : undefined,
              bottom: corner.includes('s') ? -14 : undefined,
              cursor: corner === 'nw' || corner === 'se' ? 'nwse-resize' : 'nesw-resize',
            }}
            onPointerDown={(e) => begin(e, item, corner)}
            onPointerMove={move}
            onPointerUp={end}
            onPointerCancel={end}
          >
            <div className="size-3.5 rounded-full border-2 border-sky-500 bg-white shadow" />
          </div>
        ))}
      <button
        type="button"
        aria-label="Delete"
        className="pointer-events-auto absolute -top-11 left-1/2 flex size-8 -translate-x-1/2 items-center justify-center rounded-full bg-white text-stone-700 shadow-md hover:text-red-600"
        onPointerDown={(e) => {
          e.stopPropagation()
          e.preventDefault()
        }}
        onClick={() => onDelete(item.id)}
      >
        <X className="size-4" />
      </button>
    </div>
  )
}
