// Inky Impression 4.0" Spectra 6 (E640) resolution. Posted images are exactly this size.
export const CANVAS_WIDTH = 600
export const CANVAS_HEIGHT = 400

// The drawing layer keeps extra pixels so strokes look crisp on high-DPI screens.
export const DRAW_RESOLUTION = 2

export const FONT_FAMILY = 'Helvetica, Arial, sans-serif'
export const FONT_WEIGHT = 500
export const LINE_HEIGHT = 1.2
export const TEXT_PADDING = 0.15 // em on each side, so the bounding box breathes
export const TEXT_PLACEHOLDER = 'Type'

// The Spectra 6 inks as the Inky driver models them at its default saturation (0.5), so
// strokes in these colours land on a pure ink on the panel instead of being dithered.
export const PALETTE = [
  { name: 'Black', value: '#000000' },
  { name: 'Red', value: '#ce2426' },
  { name: 'Yellow', value: '#e8df24' },
  { name: 'Green', value: '#1dad23' },
  { name: 'Blue', value: '#1f1eaf' },
] as const

export const PEN_WIDTH = 4
export const ERASER_WIDTH = 28

export type ImageItem = {
  id: string
  kind: 'image'
  src: string
  x: number
  y: number
  w: number
  h: number
}

export type TextItem = {
  id: string
  kind: 'text'
  text: string
  x: number
  y: number
  fontSize: number
  color: string
}

export type Item = ImageItem | TextItem
export type Box = { x: number; y: number; w: number; h: number }

export const fontFor = (size: number) => `${FONT_WEIGHT} ${size}px ${FONT_FAMILY}`

let measureCtx: CanvasRenderingContext2D | null = null

/** Size of a text block in canvas units, including padding. Measured with canvas so export matches. */
export function measureText(text: string, fontSize: number): { w: number; h: number } {
  measureCtx ??= document.createElement('canvas').getContext('2d')!
  measureCtx.font = fontFor(fontSize)
  const lines = text.split('\n')
  const width = Math.max(...lines.map((line) => measureCtx!.measureText(line || ' ').width))
  const pad = fontSize * TEXT_PADDING
  return { w: Math.max(width, fontSize * 0.6) + pad * 2, h: lines.length * fontSize * LINE_HEIGHT + pad * 2 }
}

export function boxOf(item: Item): Box {
  if (item.kind === 'image') return { x: item.x, y: item.y, w: item.w, h: item.h }
  // Empty text is sized to its placeholder, so the box frames what is on screen.
  return { x: item.x, y: item.y, ...measureText(item.text || TEXT_PLACEHOLDER, item.fontSize) }
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = reject
    img.src = src
  })
}

/** Flatten white background + images/text + drawing layer into a CANVAS_WIDTH × CANVAS_HEIGHT PNG. */
export async function exportPng(items: Item[], drawing: HTMLCanvasElement | null): Promise<Blob> {
  const canvas = document.createElement('canvas')
  canvas.width = CANVAS_WIDTH
  canvas.height = CANVAS_HEIGHT
  const ctx = canvas.getContext('2d')!
  ctx.imageSmoothingQuality = 'high'
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT)

  for (const item of items) {
    if (item.kind === 'image') {
      ctx.drawImage(await loadImage(item.src), item.x, item.y, item.w, item.h)
    } else if (item.text.trim()) {
      const pad = item.fontSize * TEXT_PADDING
      const lineHeight = item.fontSize * LINE_HEIGHT
      ctx.font = fontFor(item.fontSize)
      ctx.fillStyle = item.color
      ctx.textBaseline = 'middle'
      item.text.split('\n').forEach((line, i) => {
        ctx.fillText(line, item.x + pad, item.y + pad + (i + 0.5) * lineHeight)
      })
    }
  }

  if (drawing) ctx.drawImage(drawing, 0, 0, CANVAS_WIDTH, CANVAS_HEIGHT)
  return new Promise((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('Export failed'))), 'image/png'),
  )
}

/** Read an image file, downscaled so it stays light in memory, and its natural size. */
export async function readImageFile(file: File): Promise<{ src: string; width: number; height: number }> {
  const url = URL.createObjectURL(file)
  try {
    const img = await loadImage(url)
    const maxSide = Math.max(CANVAS_WIDTH, CANVAS_HEIGHT) * 2
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight))
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(img.naturalWidth * scale)
    canvas.height = Math.round(img.naturalHeight * scale)
    canvas.getContext('2d')!.drawImage(img, 0, 0, canvas.width, canvas.height)
    const type = file.type === 'image/jpeg' ? 'image/jpeg' : 'image/png'
    return { src: canvas.toDataURL(type, 0.92), width: canvas.width, height: canvas.height }
  } finally {
    URL.revokeObjectURL(url)
  }
}
