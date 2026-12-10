import { useAction, useQuery } from 'convex/react'
import { ArrowLeft, Bluetooth, Check, Loader2, Lock, MonitorSmartphone, Wifi, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { api } from '../../convex/_generated/api'
import type { Id } from '../../convex/_generated/dataModel'
import {
  BleTransport,
  DeviceSession,
  HttpTransport,
  type ConnectParams,
  type DeviceStatus,
  type Security,
  type WifiNetwork,
} from '../lib/einkSetup'

type View = 'intro' | 'opening' | 'networks' | 'credentials' | 'progress' | 'portal' | 'lost' | 'done'
type Selected = { ssid: string; security: Security; hidden: boolean; manual?: boolean }

const SECURITY_LABEL: Record<Security, string> = {
  open: 'Open network',
  owe: 'Open network',
  'wpa-psk': 'Password',
  sae: 'Password (WPA3)',
  'wpa-eap': 'Username and password',
  wep: 'Not supported',
}
const simParam = new URLSearchParams(location.search).get('sim')
const SIM_URL = simParam?.startsWith('http') ? simParam : 'http://localhost:8080'
const SHOW_SIM = simParam !== null || ['localhost', '127.0.0.1'].includes(location.hostname)
const isOpen = (s: Security) => s === 'open' || s === 'owe'

export function SetupWizard({ passcode, onClose }: { passcode: string; onClose: () => void }) {
  const createPairing = useAction(api.devices.createPairing)

  const [view, setView] = useState<View>('intro')
  const [error, setError] = useState('')
  const [networks, setNetworks] = useState<WifiNetwork[] | null>(null)
  const [selected, setSelected] = useState<Selected | null>(null)
  const [status, setStatus] = useState<DeviceStatus | null>(null)
  const [pairing, setPairing] = useState<{ token: string; pairingId: Id<'pairingTokens'> } | null>(null)
  const [doneName, setDoneName] = useState('')
  const [busy, setBusy] = useState(false)
  // Render-side copies of values the async callbacks keep in refs.
  const [deviceName, setDeviceName] = useState('frame')
  const [attemptId, setAttemptIdState] = useState<number | null>(null)
  const [usingSim, setUsingSim] = useState(false)

  const sessionRef = useRef<DeviceSession | null>(null)
  const attemptRef = useRef<number | null>(null)
  const viewRef = useRef(view)
  const doneRef = useRef(false)

  const setAttempt = (id: number | null) => {
    attemptRef.current = id
    setAttemptIdState(id)
  }

  const go = useCallback((next: View, err = '') => {
    viewRef.current = next
    setView(next)
    setError(err)
  }, [])

  const finish = useCallback((name: string) => {
    if (doneRef.current) return
    doneRef.current = true
    setDoneName(name)
    go('done')
    setTimeout(() => sessionRef.current?.close(), 3000)
  }, [go])

  useEffect(() => () => sessionRef.current?.close(), [])

  // The server marks the pairing token used as soon as the device checks in with it.
  const pairingStatus = useQuery(api.devices.pairingStatus, pairing ? { passcode, pairingId: pairing.pairingId } : 'skip')
  useEffect(() => {
    if (pairingStatus?.status === 'linked' && attemptRef.current !== null) finish(pairingStatus.device?.name ?? 'Your frame')
  }, [pairingStatus, finish])

  const onStatus = useCallback(
    (s: DeviceStatus) => {
      setStatus(s)
      if (doneRef.current || attemptRef.current === null) return
      if (!['progress', 'portal', 'lost'].includes(viewRef.current)) return
      if (!s.attempt || s.attempt.id !== attemptRef.current) return
      if (s.state === 'setup' && s.attempt.result === 'failed') return go('credentials', s.attempt.error?.message ?? "Couldn't connect.")
      if (s.state === 'portal') return go('portal')
      if (s.state === 'online') {
        if (s.cloud.claimed) return finish(s.device.name)
        return go('progress')
      }
      if (s.state === 'connecting') go('progress')
    },
    [go, finish],
  )

  async function loadNetworks(refresh: boolean) {
    go('networks')
    setNetworks(null)
    try {
      setNetworks(await sessionRef.current!.scan(refresh))
    } catch (err) {
      setNetworks([])
      setError((err as Error).message)
    }
  }

  async function openSession(sim: boolean) {
    go('opening')
    const transport = sim ? new HttpTransport(SIM_URL) : new BleTransport()
    try {
      // Reuse the token on reconnect: the device may already hold it.
      const [p, session] = await Promise.all([pairing ?? createPairing({ passcode }), DeviceSession.connect(transport)])
      setPairing({ token: p.token, pairingId: p.pairingId })
      sessionRef.current?.close()
      sessionRef.current = session
      setDeviceName(session.info?.name ?? 'frame')
      setUsingSim(sim)
      setStatus(session.status)
      session.onStatus(onStatus)
      session.onDisconnect(() => {
        if (!doneRef.current && sessionRef.current === session) go('lost')
      })
      if (attemptRef.current !== null && session.status?.attempt?.id === attemptRef.current) {
        go('progress') // reconnected mid-attempt: keep following it
        onStatus(session.status)
      } else {
        setAttempt(null)
        await loadNetworks(false)
      }
    } catch (err) {
      transport.close()
      const e = err as Error
      const cancelled = e?.name === 'NotFoundError' || /cancel/i.test(e?.message ?? '')
      go('intro', cancelled ? '' : `Couldn't connect to the frame: ${e.message}`)
    }
  }

  async function connect(params: ConnectParams) {
    setBusy(true)
    try {
      setAttempt(await sessionRef.current!.connectWifi({ ...params, pairing_token: pairing?.token }))
      go('progress')
    } catch (err) {
      go('credentials', (err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  let title = 'Add a frame'
  let body: ReactNode = null

  if (view === 'intro') {
    const ble = BleTransport.isSupported()
    body = (
      <>
        <ErrorText text={error} />
        <ol className="list-decimal space-y-2 pl-5 text-stone-700">
          <li>
            Plug in the frame and wait until its screen says <b>Connect to Wi‑Fi</b>.
          </li>
          {ble && (
            <li>
              Click <b>Connect</b> and pick the frame (named like <Mono>Frame‑7F3A</Mono>).
            </li>
          )}
        </ol>
        {ble ? (
          <PrimaryButton onClick={() => openSession(false)}>
            <Bluetooth className="size-5" /> Connect with Bluetooth
          </PrimaryButton>
        ) : (
          <p className="mt-5 rounded-2xl bg-amber-50 p-4 text-sm text-stone-700 ring-1 ring-amber-200">
            Scan the QR code on the frame with your phone's camera. A page opens where you pick your Wi‑Fi, and the frame is added here
            automatically.
          </p>
        )}
        {SHOW_SIM && (
          <SecondaryButton onClick={() => openSession(true)}>
            <MonitorSmartphone className="size-5" /> Use simulator ({new URL(SIM_URL).host})
          </SecondaryButton>
        )}
        {ble && <p className="mt-5 text-sm text-stone-500">Or scan the QR code on the frame with your phone's camera.</p>}
      </>
    )
  } else if (view === 'opening') {
    title = 'Connecting to the frame'
    body = <Spinner>Connecting to the frame…</Spinner>
  } else if (view === 'networks') {
    title = 'Choose Wi‑Fi'
    body =
      networks === null ? (
        <Spinner>{deviceName} is looking for networks…</Spinner>
      ) : (
        <>
          <p className="text-sm text-stone-500">
            Connected to <b>{deviceName}</b>. Which network should it use?
          </p>
          <ErrorText text={error} />
          <ul className="mt-3 max-h-[50vh] divide-y divide-stone-100 overflow-y-auto">
            {networks.length === 0 && <li className="py-4 text-sm text-stone-500">No networks found.</li>}
            {networks.map((n) => (
              <li key={n.ssid}>
                <button
                  type="button"
                  disabled={n.security === 'wep'}
                  onClick={() => {
                    setSelected({ ssid: n.ssid, security: n.security, hidden: false })
                    go('credentials')
                  }}
                  className="flex w-full items-center justify-between gap-3 px-1 py-3 text-left hover:bg-stone-50 disabled:opacity-40"
                >
                  <span className="truncate font-medium">{n.ssid}</span>
                  <span className="flex shrink-0 items-center gap-1.5 text-xs text-stone-500">
                    {!isOpen(n.security) && <Lock className="size-3.5" />}
                    <SignalBars signal={n.signal} />
                    {n.band} GHz
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <div className="mt-3 flex justify-between text-sm">
            <button type="button" className="underline" onClick={() => loadNetworks(true)}>
              Scan again
            </button>
            <button
              type="button"
              className="underline"
              onClick={() => {
                setSelected({ ssid: '', security: 'wpa-psk', hidden: true, manual: true })
                go('credentials')
              }}
            >
              Other / hidden network…
            </button>
          </div>
        </>
      )
  } else if (view === 'credentials' && selected) {
    title = selected.manual ? 'Other network' : selected.ssid
    body = (
      <CredentialsForm
        key={selected.ssid + selected.security}
        selected={selected}
        error={error}
        busy={busy}
        onSecurity={(security, ssid) => setSelected({ ...selected, security, ssid })}
        onBack={() => go('networks')}
        onSubmit={(params) => {
          setSelected({ ...selected, ssid: params.ssid })
          connect(params)
        }}
      />
    )
  } else if (view === 'progress') {
    title = 'Connecting'
    const online = status?.state === 'online'
    body = online ? (
      <>
        <p className="flex items-center gap-2 text-emerald-700">
          <Check className="size-5" /> Connected to {status.wifi.ssid}
        </p>
        <Spinner>Adding it to the site…</Spinner>
        {status.cloud.error && <p className="text-sm text-stone-500">The frame can't reach the server yet ({status.cloud.error}). It will keep trying.</p>}
      </>
    ) : (
      <>
        <Spinner>
          Connecting to <b>{selected?.ssid}</b>…
        </Spinner>
        <p className="text-sm text-stone-500">This can take a minute. The frame's screen shows progress too.</p>
      </>
    )
  } else if (view === 'portal' && status) {
    title = 'Sign‑in needed'
    const hs = status.hotspot
    body = (
      <>
        <p className="text-stone-700">
          {status.portal?.detected ? (
            <>
              <b>{status.wifi.ssid}</b> has a sign‑in page, like hotel or café Wi‑Fi.
            </>
          ) : (
            <>
              Connected to <b>{status.wifi.ssid}</b>, but there's no internet yet. If it has a sign‑in page:
            </>
          )}{' '}
          The frame can't fill in web pages, so you'll sign in for it:
        </p>
        <ol className="mt-3 list-decimal space-y-2 pl-5 text-stone-700">
          <li>
            On this phone or computer, join the Wi‑Fi <b>{hs.ssid}</b>
            {hs.password && (
              <>
                {' '}
                (password <Mono>{hs.password}</Mono>)
              </>
            )}
            . You can also scan the QR code on the frame.
          </li>
          <li>
            The network's sign‑in page should open by itself. If not, open{' '}
            <a className="underline" href="http://neverssl.com" target="_blank" rel="noreferrer">
              neverssl.com
            </a>
            .
          </li>
          <li>Sign in or accept the terms. The frame gets internet through you.</li>
          <li>Switch back to your usual Wi‑Fi afterwards.</li>
        </ol>
        {hs.error && <ErrorText text={`The frame couldn't start its Wi‑Fi hotspot: ${hs.error}`} />}
        <Spinner>Waiting for the frame to get internet…</Spinner>
        <button
          type="button"
          className="text-sm underline"
          onClick={() => {
            setAttempt(null)
            loadNetworks(false)
          }}
        >
          Use a different network instead
        </button>
      </>
    )
  } else if (view === 'lost') {
    title = 'Bluetooth disconnected'
    const midAttempt = attemptId !== null
    body = (
      <>
        <p className="text-stone-700">Lost the connection to the frame. {midAttempt && 'It may still be connecting, so check its screen.'}</p>
        {midAttempt && <Spinner>Waiting for the frame to be added…</Spinner>}
        <PrimaryButton onClick={() => openSession(usingSim)}>Reconnect</PrimaryButton>
      </>
    )
  } else if (view === 'done') {
    title = 'All set'
    body = (
      <>
        <div className="flex size-12 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
          <Check className="size-7" />
        </div>
        <h3 className="mt-3 text-lg font-semibold">{doneName} is online</h3>
        <p className="text-stone-500">It's on Wi‑Fi, added to the site, and will show the newest drawing.</p>
        <PrimaryButton onClick={onClose}>Done</PrimaryButton>
      </>
    )
  }

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-3" onClick={onClose}>
      <div className="w-full max-w-md rounded-3xl bg-white p-6 shadow-2xl select-text" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Wifi className="size-5 text-stone-400" />
            {title}
          </h2>
          <button type="button" aria-label="Close" onClick={onClose} className="flex size-9 items-center justify-center rounded-full hover:bg-stone-100">
            <X className="size-5" />
          </button>
        </div>
        {body}
      </div>
    </div>
  )
}

function CredentialsForm({
  selected,
  error,
  busy,
  onSecurity,
  onBack,
  onSubmit,
}: {
  selected: Selected
  error: string
  busy: boolean
  onSecurity: (s: Security, ssid: string) => void
  onBack: () => void
  onSubmit: (p: ConnectParams & { ssid: string }) => void
}) {
  const [ssid, setSsid] = useState(selected.ssid)
  const [identity, setIdentity] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const needsPassword = !isOpen(selected.security)

  function submit(e: FormEvent) {
    e.preventDefault()
    const params: ConnectParams & { ssid: string } = { ssid: selected.manual ? ssid.trim() : selected.ssid, security: selected.security, hidden: selected.hidden }
    if (needsPassword) params.password = password
    if (selected.security === 'wpa-eap') params.identity = identity.trim()
    onSubmit(params)
  }

  return (
    <form onSubmit={submit}>
      <p className="text-sm text-stone-500">{SECURITY_LABEL[selected.security]}</p>
      <ErrorText text={error} />
      {selected.manual && (
        <>
          <Field label="Network name">
            <input required maxLength={32} autoCapitalize="off" value={ssid} onChange={(e) => setSsid(e.target.value)} className={INPUT} />
          </Field>
          <Field label="Security">
            <select value={selected.security} onChange={(e) => onSecurity(e.target.value as Security, ssid)} className={INPUT}>
              <option value="wpa-psk">WPA/WPA2 password</option>
              <option value="sae">WPA3 password</option>
              <option value="wpa-eap">Enterprise (username and password)</option>
              <option value="open">None (open)</option>
            </select>
          </Field>
        </>
      )}
      {selected.security === 'wpa-eap' && (
        <Field label="Username">
          <input required autoCapitalize="off" autoComplete="username" value={identity} onChange={(e) => setIdentity(e.target.value)} className={INPUT} />
        </Field>
      )}
      {needsPassword ? (
        <>
          <Field label="Password">
            <input
              required
              autoFocus={!selected.manual && selected.security !== 'wpa-eap'}
              type={show ? 'text' : 'password'}
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={INPUT}
            />
          </Field>
          <label className="mt-2 flex items-center gap-2 text-sm text-stone-600">
            <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /> Show password
          </label>
        </>
      ) : (
        <p className="mt-3 text-sm text-stone-500">No password needed. If the network has a sign‑in page (hotel, café, airport), we'll walk you through it next.</p>
      )}
      <PrimaryButton type="submit" disabled={busy}>
        {busy ? <Loader2 className="size-5 animate-spin" /> : 'Connect'}
      </PrimaryButton>
      <button type="button" onClick={onBack} className="mt-3 flex items-center gap-1 text-sm underline">
        <ArrowLeft className="size-4" /> Back to networks
      </button>
    </form>
  )
}

const INPUT = 'w-full rounded-xl border border-stone-300 bg-white px-3 py-2.5 outline-none focus:border-stone-900 focus:ring-2 focus:ring-stone-200'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="mt-3 block">
      <span className="mb-1 block text-sm text-stone-500">{label}</span>
      {children}
    </label>
  )
}

function PrimaryButton({ children, onClick, type = 'button', disabled }: { children: ReactNode; onClick?: () => void; type?: 'button' | 'submit'; disabled?: boolean }) {
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      className="mt-5 flex w-full items-center justify-center gap-2 rounded-full bg-stone-900 px-4 py-3 font-medium text-white hover:bg-stone-800 disabled:opacity-50"
    >
      {children}
    </button>
  )
}

function SecondaryButton({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="mt-3 flex w-full items-center justify-center gap-2 rounded-full bg-white px-4 py-3 font-medium ring-1 ring-stone-300 hover:bg-stone-50"
    >
      {children}
    </button>
  )
}

function Spinner({ children }: { children: ReactNode }) {
  return (
    <p className="my-4 flex items-center gap-3 text-stone-700">
      <Loader2 className="size-5 shrink-0 animate-spin text-stone-400" />
      <span>{children}</span>
    </p>
  )
}

function ErrorText({ text }: { text: string }) {
  return text ? <p className="mt-2 text-sm text-red-600">{text}</p> : null
}

function Mono({ children }: { children: ReactNode }) {
  return <code className="rounded bg-stone-100 px-1.5 py-0.5 font-mono text-[0.9em]">{children}</code>
}

function SignalBars({ signal }: { signal: number }) {
  const bars = signal >= 75 ? 4 : signal >= 50 ? 3 : signal >= 25 ? 2 : 1
  return (
    <span className="flex h-3 items-end gap-px" aria-label={`Signal ${signal}%`}>
      {[1, 2, 3, 4].map((i) => (
        <span key={i} className={`w-0.5 rounded-sm ${i <= bars ? 'bg-stone-600' : 'bg-stone-300'}`} style={{ height: `${i * 25}%` }} />
      ))}
    </span>
  )
}
