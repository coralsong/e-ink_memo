import type P5 from 'p5'
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from 'react'
import { CANVAS_HEIGHT, CANVAS_WIDTH, DRAW_RESOLUTION, ERASER_WIDTH, PEN_WIDTH } from '../lib/canvas'

export type Tool = 'pen' | 'eraser'
export type DrawingHandle = {
  /** The p5 canvas (CANVAS_WIDTH × CANVAS_HEIGHT at DRAW_RESOLUTION), or null while p5 loads. */
  canvas: () => HTMLCanvasElement | null
  clear: () => void
}

type Point = { x: number; y: number }
type StrokePoint = Point & { mx: number; my: number }

type Props = {
  handleRef: Ref<DrawingHandle>
  active: boolean
  tool: Tool
  color: string
  scale: number // screen px per canvas unit
}

/**
 * Freehand layer that sits above images and text, drawn with p5 (instance mode).
 * Erasing only affects strokes. Coordinates are canvas units (600 × 400); p5's pixel
 * density keeps DRAW_RESOLUTION× more pixels so strokes stay crisp on high-DPI screens.
 */
export function DrawingLayer({ handleRef, active, tool, color, scale }: Props) {
  const hostRef = useRef<HTMLDivElement>(null)
  const sketchRef = useRef<P5 | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [ready, setReady] = useState(false)
  const [cursor, setCursor] = useState<Point | null>(null)
  // Read by the pointer handlers, which are bound once.
  const brush = useRef({ active, tool, color })
  useEffect(() => {
    brush.current = { active, tool, color }
  }, [active, tool, color])

  useImperativeHandle(handleRef, () => ({ canvas: () => canvasRef.current, clear: () => sketchRef.current?.clear() }), [])

  useEffect(() => {
    let cancelled = false
    let instance: P5 | null = null
    const cleanups: (() => void)[] = []

    // Loaded on demand so p5 doesn't delay the editor's first paint.
    import('p5').then(({ default: p5 }) => {
      if (cancelled || !hostRef.current) return
      instance = new p5((p: P5) => {
        let last: StrokePoint | null = null

        const toCanvas = (el: HTMLCanvasElement, e: PointerEvent): Point => {
          const rect = el.getBoundingClientRect()
          return {
            x: ((e.clientX - rect.left) / rect.width) * CANVAS_WIDTH,
            y: ((e.clientY - rect.top) / rect.height) * CANVAS_HEIGHT,
          }
        }

        const withBrush = (draw: () => void) => {
          const { tool, color } = brush.current
          p.strokeCap(p.ROUND)
          p.strokeJoin(p.ROUND)
          p.noFill()
          if (tool === 'eraser') {
            p.erase()
            p.strokeWeight(ERASER_WIDTH)
          } else {
            p.stroke(color)
            p.strokeWeight(PEN_WIDTH)
          }
          draw()
          p.noErase()
        }

        // Smooth with quadratic curves through segment midpoints, flattened into short segments.
        const curve = (from: Point, ctrl: Point, to: Point) => {
          const steps = Math.max(1, Math.ceil(Math.hypot(to.x - from.x, to.y - from.y) / 2))
          p.beginShape()
          for (let i = 0; i <= steps; i++) {
            const t = i / steps
            const u = 1 - t
            p.vertex(u * u * from.x + 2 * u * t * ctrl.x + t * t * to.x, u * u * from.y + 2 * u * t * ctrl.y + t * t * to.y)
          }
          p.endShape()
        }

        p.setup = () => {
          const renderer = p.createCanvas(CANVAS_WIDTH, CANVAS_HEIGHT)
          p.pixelDensity(DRAW_RESOLUTION)
          p.noLoop() // drawn from pointer events, not every frame
          const el = renderer.elt as HTMLCanvasElement
          el.style.width = '100%'
          el.style.height = '100%'
          el.className = 'absolute inset-0 touch-none'

          const down = (e: PointerEvent) => {
            if (!brush.current.active || (e.pointerType === 'mouse' && e.button !== 0)) return
            try {
              el.setPointerCapture(e.pointerId) // keep the stroke when the pointer leaves the canvas
            } catch {
              /* pointer already gone */
            }
            const pt = toCanvas(el, e)
            withBrush(() => p.point(pt.x, pt.y)) // a single tap leaves a mark (or erases a spot)
            last = { ...pt, mx: pt.x, my: pt.y }
          }
          const move = (e: PointerEvent) => {
            if (brush.current.tool === 'eraser' && e.pointerType !== 'touch') setCursor({ x: e.offsetX, y: e.offsetY })
            if (!last) return
            const events = e.getCoalescedEvents?.() ?? []
            withBrush(() => {
              for (const ev of events.length ? events : [e]) {
                const pt = toCanvas(el, ev)
                const prev: StrokePoint = last!
                const mid = { x: (prev.x + pt.x) / 2, y: (prev.y + pt.y) / 2 }
                curve({ x: prev.mx, y: prev.my }, prev, mid)
                last = { ...pt, mx: mid.x, my: mid.y }
              }
            })
          }
          const up = () => {
            if (last) {
              const { x, y, mx, my } = last
              withBrush(() => p.line(mx, my, x, y))
            }
            last = null
          }
          const leave = () => setCursor(null)
          const listeners: [string, (e: PointerEvent) => void][] = [
            ['pointerdown', down],
            ['pointermove', move],
            ['pointerup', up],
            ['pointercancel', up],
            ['pointerleave', leave],
          ]
          for (const [type, fn] of listeners) {
            el.addEventListener(type, fn as EventListener)
            cleanups.push(() => el.removeEventListener(type, fn as EventListener))
          }
          canvasRef.current = el
          setReady(true)
        }
      }, hostRef.current)
      sketchRef.current = instance
    })

    return () => {
      cancelled = true
      cleanups.forEach((fn) => fn())
      instance?.remove()
      sketchRef.current = null
      canvasRef.current = null
      setReady(false)
    }
  }, [])

  useEffect(() => {
    const el = canvasRef.current
    if (!el) return
    el.style.pointerEvents = active ? 'auto' : 'none'
    el.style.cursor = active ? (tool === 'pen' ? 'crosshair' : 'none') : ''
  }, [ready, active, tool])

  const eraserSize = ERASER_WIDTH * scale
  return (
    <>
      <div ref={hostRef} className="pointer-events-none absolute inset-0" />
      {active && tool === 'eraser' && cursor && (
        <div
          className="pointer-events-none absolute rounded-full border border-stone-500 bg-white/40"
          style={{
            width: eraserSize,
            height: eraserSize,
            left: cursor.x - eraserSize / 2,
            top: cursor.y - eraserSize / 2,
          }}
        />
      )}
    </>
  )
}
