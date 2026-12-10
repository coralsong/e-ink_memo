import { useConvex } from 'convex/react'
import { ArrowRight } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api } from '../../convex/_generated/api'

export function PasscodeGate({ onUnlock }: { onUnlock: (passcode: string) => void }) {
  const convex = useConvex()
  const [value, setValue] = useState('')
  const [wrong, setWrong] = useState(false)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!value || busy) return
    setBusy(true)
    try {
      if (await convex.query(api.posts.checkPasscode, { passcode: value })) onUnlock(value)
      else {
        setWrong(true)
        setValue('')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="flex h-full items-center justify-center gap-2 p-6">
      <input
        autoFocus
        type="password"
        autoComplete="off"
        aria-label="Passcode"
        value={value}
        onChange={(e) => {
          setValue(e.target.value)
          setWrong(false)
        }}
        className={`w-48 rounded-full border bg-white px-4 py-2.5 text-center tracking-widest outline-none focus:ring-2 ${
          wrong ? 'border-red-400 ring-red-200' : 'border-stone-300 ring-stone-300'
        }`}
      />
      <button
        type="submit"
        aria-label="Enter"
        title="Enter"
        disabled={!value || busy}
        className="flex size-11 items-center justify-center rounded-full bg-stone-900 text-white disabled:opacity-30"
      >
        <ArrowRight className="size-5" />
      </button>
    </form>
  )
}
