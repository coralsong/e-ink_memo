import { useMutation, usePaginatedQuery } from 'convex/react'
import { Archive, ArchiveRestore, ArrowLeft, Loader2, X } from 'lucide-react'
import { useEffect, useState, type MouseEvent } from 'react'
import { api } from '../../convex/_generated/api'
import type { Id } from '../../convex/_generated/dataModel'

type Post = { _id: Id<'posts'>; _creationTime: number; archivedAt: number | null; url: string | null }

const formatDate = (t: number) =>
  new Date(t).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })

export function History({ passcode, onClose }: { passcode: string; onClose: () => void }) {
  const [archived, setArchived] = useState(false)
  const { results, status, loadMore } = usePaginatedQuery(api.posts.list, { passcode, archived }, { initialNumItems: 36 })
  const archive = useMutation(api.posts.archive)
  const unarchive = useMutation(api.posts.unarchive)
  const [open, setOpen] = useState<Post | null>(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && (open ? setOpen(null) : archived ? setArchived(false) : onClose())
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, archived, onClose])

  // Archive moves a post out of History (and off the frames); restore brings it back.
  function toggle(post: Post, e?: MouseEvent) {
    e?.stopPropagation()
    const run = post.archivedAt === null ? archive : unarchive
    run({ passcode, id: post._id })
    setOpen(null)
  }

  const label = archived ? 'Restore' : 'Archive'
  const ToggleIcon = archived ? ArchiveRestore : Archive

  return (
    <div className="fixed inset-0 z-20 flex flex-col bg-stone-100">
      <header className="flex items-center justify-between px-5 py-4">
        <div className="flex items-center gap-2">
          {archived && (
            <button
              type="button"
              aria-label="Back to history"
              title="Back to history"
              onClick={() => setArchived(false)}
              className="flex size-10 items-center justify-center rounded-full bg-white shadow hover:bg-stone-50"
            >
              <ArrowLeft className="size-5" />
            </button>
          )}
          <h2 className="text-lg font-semibold">{archived ? 'Archive' : 'History'}</h2>
        </div>
        <div className="flex gap-2">
          {!archived && (
            <button
              type="button"
              aria-label="Open archive"
              title="Archive"
              onClick={() => setArchived(true)}
              className="flex size-10 items-center justify-center rounded-full bg-white shadow hover:bg-stone-50"
            >
              <Archive className="size-5" />
            </button>
          )}
          <button type="button" aria-label="Close" title="Close" onClick={onClose} className="flex size-10 items-center justify-center rounded-full bg-white shadow hover:bg-stone-50">
            <X className="size-5" />
          </button>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto px-5 pb-8">
        {status === 'LoadingFirstPage' ? (
          <div className="flex h-40 items-center justify-center text-stone-400">
            <Loader2 className="size-6 animate-spin" />
          </div>
        ) : results.length === 0 ? (
          <p className="mt-16 text-center text-stone-500">{archived ? 'Nothing archived.' : 'Nothing posted yet.'}</p>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
              {results.map((post) => (
                <div key={post._id} className="group relative">
                  <button type="button" onClick={() => setOpen(post)} className="block w-full text-left">
                    <div className="aspect-[3/2] overflow-hidden rounded-lg bg-white shadow ring-1 ring-black/5 transition group-hover:shadow-lg">
                      {post.url && <img src={post.url} alt="" loading="lazy" className="size-full object-contain" />}
                    </div>
                    <p className="mt-1.5 text-xs text-stone-500">
                      {archived && post.archivedAt ? `Archived ${formatDate(post.archivedAt)}` : formatDate(post._creationTime)}
                    </p>
                  </button>
                  <button
                    type="button"
                    aria-label={label}
                    title={label}
                    onClick={(e) => toggle(post, e)}
                    className="absolute top-2 right-2 flex size-9 items-center justify-center rounded-full bg-white/90 text-stone-700 shadow ring-1 ring-black/5 transition hover:bg-white [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100 [@media(hover:hover)]:focus-visible:opacity-100"
                  >
                    <ToggleIcon className="size-4" />
                  </button>
                </div>
              ))}
            </div>
            {status !== 'Exhausted' && (
              <div className="mt-6 flex justify-center">
                <button
                  type="button"
                  disabled={status === 'LoadingMore'}
                  onClick={() => loadMore(36)}
                  className="rounded-full bg-white px-5 py-2 text-sm font-medium shadow hover:bg-stone-50 disabled:opacity-50"
                >
                  {status === 'LoadingMore' ? 'Loading…' : 'Load more'}
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {open && (
        <div className="fixed inset-0 z-30 flex flex-col items-center justify-center gap-3 bg-black/80 p-6" onClick={() => setOpen(null)}>
          {open.url && <img src={open.url} alt="" className="max-h-[80vh] max-w-full rounded-lg bg-white shadow-2xl" />}
          <div className="flex items-center gap-3">
            <p className="text-sm text-white/80">{formatDate(open._creationTime)}</p>
            <button
              type="button"
              aria-label={label}
              title={label}
              onClick={(e) => toggle(open, e)}
              className="flex size-10 items-center justify-center rounded-full bg-white text-stone-800 shadow hover:bg-stone-100"
            >
              <ToggleIcon className="size-5" />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
