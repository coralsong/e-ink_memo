import { useMutation } from 'convex/react'
import { Eraser, History as HistoryIcon, ImagePlus, Loader2, Monitor, Pencil, Send, Type } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react'
import { api } from '../../convex/_generated/api'
import { CANVAS_HEIGHT, CANVAS_WIDTH, exportPng, PALETTE, readImageFile, type Item } from '../lib/canvas'
import { Devices } from './Devices'
import { DrawingLayer, type DrawingHandle, type Tool } from './DrawingLayer'
import { History } from './History'
import { ItemsLayer } from './ItemsLayer'

type Mode = 'draw' | 'text' | 'image'
const ASPECT = CANVAS_WIDTH / CANVAS_HEIGHT
const DEFAULT_FONT_SIZE = 36

export function Editor({ passcode, openSetup = false }: { passcode: string; openSetup?: boolean }) {
  const [mode, setMode] = useState<Mode>('draw')
  const [tool, setTool] = useState<Tool>('pen')
  const [color, setColor] = useState<string>(PALETTE[0].value)
  const [items, setItems] = useState<Item[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [devicesOpen, setDevicesOpen] = useState(openSetup)
  const [sending, setSending] = useState(false)
  const [toast, setToast] = useState<{ text: string; error?: boolean } | null>(null)

  const drawingRef = useRef<DrawingHandle>(null)
  const stageRef = useRef<HTMLDivElement>(null)
  const areaRef = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const [stageWidth, setStageWidth] = useState(0)
  const scale = stageWidth / CANVAS_WIDTH

  const generateUploadUrl = useMutation(api.posts.generateUploadUrl)
  const createPost = useMutation(api.posts.create)

  // Fit the stage into the available area at the panel's aspect ratio.
  useLayoutEffect(() => {
    const area = areaRef.current!
    const observer = new ResizeObserver(() => {
      const { width, height } = area.getBoundingClientRect()
      setStageWidth(Math.floor(Math.min(width, height * ASPECT)))
    })
    observer.observe(area)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), 2500)
    return () => clearTimeout(t)
  }, [toast])

  // Delete / Backspace removes the selected image or text; Escape deselects.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (editingId || historyOpen || devicesOpen) return
      if (selectedId && (e.key === 'Delete' || e.key === 'Backspace')) {
        e.preventDefault()
        removeItem(selectedId)
      } else if (e.key === 'Escape') setSelectedId(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  function updateItem(id: string, patch: Partial<Item>) {
    setItems((prev) => prev.map((it) => (it.id === id ? ({ ...it, ...patch } as Item) : it)))
  }

  function removeItem(id: string) {
    setItems((prev) => prev.filter((it) => it.id !== id))
    setSelectedId((s) => (s === id ? null : s))
    setEditingId((s) => (s === id ? null : s))
  }

  // Blurring the text field ends editing (and drops it if empty) via its onBlur handler.
  function stopEditing() {
    if (editingId) (document.activeElement as HTMLElement | null)?.blur()
  }

  function select(id: string | null) {
    if (id !== editingId) stopEditing()
    setSelectedId(id)
    // Bring the selected item to the front.
    if (id) setItems((prev) => [...prev.filter((it) => it.id !== id), prev.find((it) => it.id === id)!])
  }

  function finishEditing(id: string | null) {
    if (id === null && editingId) {
      const item = items.find((it) => it.id === editingId)
      if (item?.kind === 'text' && !item.text.trim()) removeItem(editingId)
    }
    setEditingId(id)
    if (id) setSelectedId(id)
  }

  function addText(x: number, y: number) {
    const id = crypto.randomUUID()
    setItems((prev) => [...prev, { id, kind: 'text', text: '', x, y, fontSize: DEFAULT_FONT_SIZE, color: PALETTE[0].value }])
    setSelectedId(id)
    setEditingId(id)
  }

  function chooseMode(next: Mode) {
    setMode(next)
    stopEditing()
    if (next === 'draw') {
      setSelectedId(null)
    } else if (next === 'text') {
      addText(CANVAS_WIDTH / 2 - 60, CANVAS_HEIGHT / 2 - 25)
    } else {
      fileRef.current?.click()
    }
  }

  async function addImage(file: File) {
    try {
      const { src, width, height } = await readImageFile(file)
      const fit = Math.min((CANVAS_WIDTH * 0.7) / width, (CANVAS_HEIGHT * 0.7) / height)
      const w = width * fit
      const h = height * fit
      const id = crypto.randomUUID()
      setItems((prev) => [...prev, { id, kind: 'image', src, x: (CANVAS_WIDTH - w) / 2, y: (CANVAS_HEIGHT - h) / 2, w, h }])
      setSelectedId(id)
    } catch {
      setToast({ text: 'Could not open that image', error: true })
    }
  }

  function onStagePointerDown(e: PointerEvent<HTMLDivElement>) {
    if (mode === 'draw') return
    if (selectedId || editingId) {
      // First tap on empty space just finishes editing / deselects.
      setSelectedId(null)
      stopEditing()
      return
    }
    if (mode === 'text') {
      e.preventDefault()
      const rect = stageRef.current!.getBoundingClientRect()
      addText((e.clientX - rect.left) / scale - 10, (e.clientY - rect.top) / scale - DEFAULT_FONT_SIZE * 0.75)
    }
  }

  async function send() {
    if (sending) return
    setSending(true)
    stopEditing()
    setSelectedId(null)
    try {
      const blob = await exportPng(items, drawingRef.current?.canvas() ?? null)
      const uploadUrl = await generateUploadUrl({ passcode })
      const res = await fetch(uploadUrl, { method: 'POST', headers: { 'Content-Type': 'image/png' }, body: blob })
      if (!res.ok) throw new Error('Upload failed')
      const { storageId } = await res.json()
      await createPost({ passcode, storageId })
      // Start fresh for the next post.
      setItems([])
      drawingRef.current?.clear()
      setToast({ text: 'Posted!' })
    } catch {
      setToast({ text: 'Could not send. Try again.', error: true })
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="relative h-full overflow-hidden">
      {/* Canvas area */}
      <div className="absolute inset-x-16 top-4 bottom-24 sm:inset-x-24 sm:top-8">
        <div ref={areaRef} className="flex size-full items-center justify-center">
          <div
            ref={stageRef}
            className="relative rounded-xl bg-white shadow-xl ring-1 ring-black/5"
            style={{ width: stageWidth, height: stageWidth / ASPECT }}
            onPointerDown={onStagePointerDown}
          >
            {stageWidth > 0 && (
              <ItemsLayer
                items={items}
                scale={scale}
                interactive={mode !== 'draw'}
                selectedId={selectedId}
                editingId={editingId}
                onChange={updateItem}
                onSelect={select}
                onEdit={finishEditing}
                onDelete={removeItem}
              >
                <DrawingLayer handleRef={drawingRef} active={mode === 'draw'} tool={tool} color={color} scale={scale} />
              </ItemsLayer>
            )}
          </div>
        </div>
      </div>

      {/* Draw palette: left center edge */}
      {mode === 'draw' && (
        <div className="absolute top-1/2 left-3 flex -translate-y-1/2 flex-col items-center gap-2 rounded-full bg-white p-2 shadow-lg sm:left-5">
          {PALETTE.map((c) => (
            <button
              key={c.value}
              type="button"
              aria-label={c.name}
              title={c.name}
              onClick={() => {
                setColor(c.value)
                setTool('pen')
              }}
              className={`size-8 rounded-full ring-offset-2 transition ${
                color === c.value && tool === 'pen' ? 'ring-2 ring-stone-900' : 'hover:scale-110'
              }`}
              style={{ backgroundColor: c.value }}
            />
          ))}
          <div className="my-1 h-px w-6 bg-stone-200" />
          <IconButton label="Pen" active={tool === 'pen'} onClick={() => setTool('pen')}>
            <Pencil className="size-4" />
          </IconButton>
          <IconButton label="Eraser" active={tool === 'eraser'} onClick={() => setTool('eraser')}>
            <Eraser className="size-4" />
          </IconButton>
        </div>
      )}

      {/* Bottom bar */}
      <div className="absolute inset-x-0 bottom-0 flex items-center justify-between gap-2 p-4">
        <div className="flex gap-2">
          <button
            type="button"
            aria-label="History"
            title="History"
            onClick={() => setHistoryOpen(true)}
            className="flex size-12 items-center justify-center rounded-full bg-white shadow-lg hover:bg-stone-50"
          >
            <HistoryIcon className="size-5" />
          </button>
          <button
            type="button"
            aria-label="Frames"
            title="Frames"
            onClick={() => setDevicesOpen(true)}
            className="flex size-12 items-center justify-center rounded-full bg-white shadow-lg hover:bg-stone-50"
          >
            <Monitor className="size-5" />
          </button>
        </div>

        <div className="absolute left-1/2 flex -translate-x-1/2 gap-1 rounded-full bg-white p-1 shadow-lg">
          <ModeButton label="Draw" active={mode === 'draw'} onClick={() => chooseMode('draw')}>
            <Pencil className="size-5" />
          </ModeButton>
          <ModeButton label="Text" active={mode === 'text'} onClick={() => chooseMode('text')}>
            <Type className="size-5" />
          </ModeButton>
          <ModeButton label="Image" active={mode === 'image'} onClick={() => chooseMode('image')}>
            <ImagePlus className="size-5" />
          </ModeButton>
        </div>

        <button
          type="button"
          aria-label="Send"
          title="Send"
          onClick={send}
          disabled={sending}
          className="flex size-12 items-center justify-center rounded-full bg-stone-900 text-white shadow-lg hover:bg-stone-800 disabled:opacity-60"
        >
          {sending ? <Loader2 className="size-5 animate-spin" /> : <Send className="size-5" />}
        </button>
      </div>

      {toast && (
        <div
          className={`absolute bottom-24 left-1/2 -translate-x-1/2 rounded-full px-4 py-2 text-sm font-medium text-white shadow-lg ${
            toast.error ? 'bg-red-600' : 'bg-emerald-600'
          }`}
        >
          {toast.text}
        </div>
      )}

      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) addImage(file)
          e.target.value = ''
        }}
      />

      {historyOpen && <History passcode={passcode} onClose={() => setHistoryOpen(false)} />}
      {devicesOpen && <Devices passcode={passcode} startSetup={openSetup} onClose={() => setDevicesOpen(false)} />}
    </div>
  )
}

function ModeButton({ label, active, onClick, children }: { label: string; active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      aria-pressed={active}
      className={`flex size-10 items-center justify-center rounded-full transition ${
        active ? 'bg-stone-900 text-white' : 'text-stone-600 hover:bg-stone-100'
      }`}
    >
      {children}
    </button>
  )
}

function IconButton({ label, active, onClick, children }: { label: string; active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={active}
      onClick={onClick}
      className={`flex size-9 items-center justify-center rounded-full transition ${
        active ? 'bg-stone-900 text-white' : 'text-stone-600 hover:bg-stone-100'
      }`}
    >
      {children}
    </button>
  )
}
