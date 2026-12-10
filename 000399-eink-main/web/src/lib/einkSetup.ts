// Client for the Pi's setup protocol (device/einkd/protocol.py), over Web Bluetooth
// or, for the simulator, over the device's local HTTP API.

export const SERVICE_UUID = '09e90001-9e4f-4b29-a835-d6fade8a46b1'
export const RX_UUID = '09e90002-9e4f-4b29-a835-d6fade8a46b1' // we write
export const TX_UUID = '09e90003-9e4f-4b29-a835-d6fade8a46b1' // device notifies
export const NAME_PREFIX = 'Frame'
const CHUNK_SIZE = 160
const FLAG_FINAL = 0x01

export type Security = 'open' | 'wpa-psk' | 'sae' | 'wpa-eap' | 'wep' | 'owe'
export type WifiNetwork = { ssid: string; signal: number; security: Security; channel: number; band: string; in_use: boolean }
export type DeviceStatus = {
  state: 'starting' | 'setup' | 'connecting' | 'portal' | 'online'
  device: { id: string; short_id: string; name: string; fw: string }
  wifi: { ssid: string | null; connected: boolean; channel: number; signal: number }
  attempt: { id: number; ssid: string; result: 'pending' | 'connected' | 'failed'; error: { code: string; message: string } | null } | null
  portal: { detected: boolean; ssid: string | null } | null
  hotspot: { active: boolean; mode: string | null; ssid: string; password: string | null; error: string | null }
  cloud: { claimed: boolean | null; name: string | null; error: string | null; pairing_error: string | null; claim_code: string | null; claim_url: string | null }
}
export type DeviceInfo = { device_id: string; short_id: string; name: string; fw: string; status: DeviceStatus }
export type ConnectParams = { ssid: string; password?: string; identity?: string; security?: Security; hidden?: boolean; pairing_token?: string }

type Message = { id?: number; ok?: boolean; result?: unknown; error?: { code: string; message: string }; event?: string; status?: DeviceStatus }

export function encodeMessage(obj: unknown, chunkSize = CHUNK_SIZE): Uint8Array[] {
  const data = new TextEncoder().encode(JSON.stringify(obj))
  const step = chunkSize - 1
  const chunks: Uint8Array[] = []
  let i = 0
  do {
    const part = data.subarray(i, i + step)
    i += step
    const chunk = new Uint8Array(part.length + 1)
    chunk[0] = i >= data.length ? FLAG_FINAL : 0
    chunk.set(part, 1)
    chunks.push(chunk)
  } while (i < data.length)
  return chunks
}

export class Reassembler {
  private parts: Uint8Array[] = []
  private size = 0

  feed(chunk: Uint8Array): Message | null {
    if (!chunk.length) return null
    this.parts.push(chunk.slice(1))
    this.size += chunk.length - 1
    if (this.size > 64 * 1024) {
      this.parts = []
      this.size = 0
      throw new Error('message too large')
    }
    if (!(chunk[0] & FLAG_FINAL)) return null
    const all = new Uint8Array(this.size)
    let off = 0
    for (const p of this.parts) {
      all.set(p, off)
      off += p.length
    }
    this.parts = []
    this.size = 0
    return JSON.parse(new TextDecoder().decode(all)) as Message
  }
}

interface Transport {
  label: string
  onMessage: (msg: Message) => void
  onDisconnect: () => void
  open(): Promise<void>
  send(obj: unknown): Promise<void>
  close(): void
}

// Minimal Web Bluetooth typings (not in TypeScript's DOM lib).
type GattCharacteristic = EventTarget & {
  value?: DataView
  startNotifications(): Promise<unknown>
  writeValueWithResponse(data: BufferSource): Promise<void>
}
type BluetoothDevice = EventTarget & {
  name?: string
  gatt?: {
    connect(): Promise<{ getPrimaryService(uuid: string): Promise<{ getCharacteristic(uuid: string): Promise<GattCharacteristic> }> }>
    disconnect(): void
  }
}
type Bluetooth = { requestDevice(options: unknown): Promise<BluetoothDevice> }
const bluetooth = () => (navigator as Navigator & { bluetooth?: Bluetooth }).bluetooth

export class BleTransport implements Transport {
  static isSupported() {
    return typeof navigator !== 'undefined' && !!bluetooth()
  }

  onMessage: (msg: Message) => void = () => {}
  onDisconnect: () => void = () => {}
  private device?: BluetoothDevice
  private rx?: GattCharacteristic
  private reassembler = new Reassembler()
  private queue: Promise<void> = Promise.resolve()

  get label() {
    return this.device?.name ?? 'device'
  }

  /** Must be called from a click (the browser shows its device picker). */
  async open() {
    this.device = await bluetooth()!.requestDevice({
      filters: [{ services: [SERVICE_UUID] }, { namePrefix: NAME_PREFIX }],
      optionalServices: [SERVICE_UUID],
    })
    this.device.addEventListener('gattserverdisconnected', () => this.onDisconnect())
    const server = await this.device.gatt!.connect()
    const service = await server.getPrimaryService(SERVICE_UUID)
    this.rx = await service.getCharacteristic(RX_UUID)
    const tx = await service.getCharacteristic(TX_UUID)
    tx.addEventListener('characteristicvaluechanged', () => {
      const v = tx.value
      if (!v) return
      try {
        const msg = this.reassembler.feed(new Uint8Array(v.buffer, v.byteOffset, v.byteLength))
        if (msg) this.onMessage(msg)
      } catch (err) {
        console.warn('bad message from device', err)
      }
    })
    await tx.startNotifications()
  }

  send(obj: unknown) {
    // Serialize writes: interleaved chunks from two messages would corrupt both.
    const run = async () => {
      for (const chunk of encodeMessage(obj)) await this.rx!.writeValueWithResponse(chunk as Uint8Array<ArrayBuffer>)
    }
    this.queue = this.queue.then(run, run)
    return this.queue
  }

  close() {
    try {
      this.device?.gatt?.disconnect()
    } catch {
      /* already gone */
    }
  }
}

/** The device's local HTTP API: the simulator (einkd with config.dev.toml). */
export class HttpTransport implements Transport {
  onMessage: (msg: Message) => void = () => {}
  onDisconnect: () => void = () => {}
  private timer: ReturnType<typeof setTimeout> | null = null
  private failures = 0
  private base: string

  constructor(baseUrl: string) {
    this.base = baseUrl.replace(/\/$/, '')
  }

  get label() {
    return `simulator (${new URL(this.base).host})`
  }

  async open() {
    const res = await fetch(`${this.base}/api/info`)
    if (!res.ok) throw new Error(`device answered HTTP ${res.status}`)
    this.poll()
  }

  private poll() {
    this.timer = setTimeout(async () => {
      try {
        const res = await fetch(`${this.base}/api/status`, { cache: 'no-store' })
        this.onMessage({ event: 'status', status: (await res.json()) as DeviceStatus })
        this.failures = 0
      } catch {
        if (++this.failures === 10) this.onDisconnect()
      }
      if (this.timer !== null) this.poll()
    }, 1000)
  }

  async send(obj: unknown) {
    const res = await fetch(`${this.base}/api/rpc`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(obj) })
    this.onMessage((await res.json()) as Message)
  }

  close() {
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
  }
}

export class DeviceError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

type Pending = { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: ReturnType<typeof setTimeout> }

export class DeviceSession {
  static async connect(transport: Transport) {
    const session = new DeviceSession(transport)
    await transport.open()
    session.info = (await session.request('info')) as DeviceInfo
    session.status = session.info.status
    return session
  }

  transport: Transport
  info: DeviceInfo | null = null
  status: DeviceStatus | null = null
  private nextId = 1
  private pending = new Map<number, Pending>()
  private statusListeners = new Set<(s: DeviceStatus) => void>()
  private disconnectListeners = new Set<() => void>()

  private constructor(transport: Transport) {
    this.transport = transport
    transport.onMessage = (msg) => this.handle(msg)
    transport.onDisconnect = () => {
      for (const p of this.pending.values()) p.reject(new DeviceError('disconnected', 'Lost connection to the device.'))
      this.pending.clear()
      for (const cb of this.disconnectListeners) cb()
    }
  }

  private handle(msg: Message) {
    if (msg.event === 'status' && msg.status) {
      this.status = msg.status
      for (const cb of this.statusListeners) cb(msg.status)
      return
    }
    const p = msg.id === undefined ? undefined : this.pending.get(msg.id)
    if (!p) return
    this.pending.delete(msg.id!)
    clearTimeout(p.timer)
    if (msg.ok) p.resolve(msg.result)
    else p.reject(new DeviceError(msg.error?.code ?? 'error', msg.error?.message ?? 'Device error.'))
  }

  request(cmd: string, params: Record<string, unknown> = {}, timeoutMs = 30000): Promise<unknown> {
    const id = this.nextId++
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new DeviceError('timeout', "The device didn't answer."))
      }, timeoutMs)
      this.pending.set(id, { resolve, reject, timer })
      this.transport.send({ id, cmd, ...params }).catch((err: Error) => {
        clearTimeout(timer)
        this.pending.delete(id)
        reject(new DeviceError('send_failed', err?.message ?? "Couldn't send to the device."))
      })
    })
  }

  async scan(refresh = false) {
    return ((await this.request('scan', { refresh }, 45000)) as { networks: WifiNetwork[] }).networks
  }

  async connectWifi(params: ConnectParams) {
    return ((await this.request('connect', params)) as { attempt: number }).attempt
  }

  onStatus(cb: (s: DeviceStatus) => void) {
    this.statusListeners.add(cb)
    return () => this.statusListeners.delete(cb)
  }

  onDisconnect(cb: () => void) {
    this.disconnectListeners.add(cb)
    return () => this.disconnectListeners.delete(cb)
  }

  close() {
    this.transport.close()
  }
}
