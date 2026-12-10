import { useMutation, useQuery } from 'convex/react'
import { Loader2, Pencil, Plus, Trash2, Wifi, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../../convex/_generated/api'
import { SetupWizard } from './SetupWizard'

const timeAgo = (t: number, now: number) => {
  const s = Math.max(0, Math.round((now - t) / 1000))
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  return new Date(t).toLocaleDateString()
}

export function Devices({ passcode, startSetup, onClose }: { passcode: string; startSetup?: boolean; onClose: () => void }) {
  const data = useQuery(api.devices.list, { passcode })
  const rename = useMutation(api.devices.rename)
  const remove = useMutation(api.devices.remove)
  const add = useMutation(api.devices.add)
  const [wizard, setWizard] = useState(startSetup ?? false)
  const [now, setNow] = useState(() => Date.now())

  // Queries don't rerun as time passes, so "online" is computed against a ticking clock.
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 10_000)
    return () => clearInterval(t)
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && !wizard && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [wizard, onClose])

  const onlineWindow = (data?.checkinIntervalS ?? 60) * 3 * 1000
  const found = data?.unlinked.filter((d) => now - d.lastSeen < 10 * 60_000) ?? []

  return (
    <div className="fixed inset-0 z-20 flex flex-col bg-stone-100 select-text">
      <header className="flex items-center justify-between px-5 py-4">
        <h2 className="text-lg font-semibold">Frames</h2>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setWizard(true)}
            className="flex h-10 items-center gap-1.5 rounded-full bg-stone-900 px-4 text-sm font-medium text-white shadow hover:bg-stone-800"
          >
            <Plus className="size-4" /> Add frame
          </button>
          <button type="button" aria-label="Close" onClick={onClose} className="flex size-10 items-center justify-center rounded-full bg-white shadow hover:bg-stone-50">
            <X className="size-5" />
          </button>
        </div>
      </header>

      <div className="mx-auto w-full max-w-2xl flex-1 overflow-y-auto px-5 pb-8">
        {found.map((d) => (
          <div key={d.id} className="mb-3 flex items-center justify-between gap-3 rounded-2xl bg-amber-50 p-4 ring-1 ring-amber-200">
            <p className="text-sm">
              <b>{d.name}</b> is online but not added yet.
            </p>
            <button
              type="button"
              onClick={() => add({ passcode, deviceId: d.id })}
              className="shrink-0 rounded-full bg-stone-900 px-4 py-2 text-sm font-medium text-white"
            >
              Add
            </button>
          </div>
        ))}

        {data === undefined ? (
          <div className="flex h-40 items-center justify-center text-stone-400">
            <Loader2 className="size-6 animate-spin" />
          </div>
        ) : data.devices.length === 0 ? (
          <div className="mt-16 text-center text-stone-500">
            <Wifi className="mx-auto mb-3 size-8 text-stone-300" />
            <p>No frames yet.</p>
            <p className="text-sm">
              Plug one in, then press <b>Add frame</b>.
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-stone-100 rounded-2xl bg-white shadow ring-1 ring-black/5">
            {data.devices.map((d) => {
              const online = now - d.lastSeen < onlineWindow
              return (
                <li key={d.id} className="flex items-center justify-between gap-3 px-4 py-3.5">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className={`size-2 rounded-full ${online ? 'bg-emerald-500' : 'bg-stone-300'}`} />
                      <span className="truncate font-medium">{d.name}</span>
                    </div>
                    <p className="truncate text-xs text-stone-500">
                      {online ? 'Online' : 'Offline'}
                      {d.ssid && ` · Wi‑Fi ${d.ssid}`} · seen {timeAgo(d.lastSeen, now)} · {d.shortId}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-1">
                    <button
                      type="button"
                      aria-label={`Rename ${d.name}`}
                      title="Rename"
                      onClick={() => {
                        const name = prompt('Frame name', d.name)
                        if (name?.trim()) rename({ passcode, deviceId: d.id, name }).catch((e: Error) => alert(e.message))
                      }}
                      className="flex size-9 items-center justify-center rounded-full text-stone-500 hover:bg-stone-100"
                    >
                      <Pencil className="size-4" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Remove ${d.name}`}
                      title="Remove"
                      onClick={() => {
                        if (confirm(`Remove ${d.name} from this list? It keeps its Wi‑Fi and keeps showing drawings.`)) remove({ passcode, deviceId: d.id })
                      }}
                      className="flex size-9 items-center justify-center rounded-full text-stone-500 hover:bg-stone-100"
                    >
                      <Trash2 className="size-4" />
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </div>

      {wizard && <SetupWizard passcode={passcode} onClose={() => setWizard(false)} />}
    </div>
  )
}
