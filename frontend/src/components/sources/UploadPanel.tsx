import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, FileUp, UploadCloud, X, XCircle } from 'lucide-react'
import { useEffect, useRef, useState, type DragEvent } from 'react'

import { ApiError, uploadDocument, type DocumentInfo } from '../../api/client'
import { keys, refreshUsage } from '../../api/hooks'
import { cn } from '../../lib/cn'
import { formatBytes } from '../../lib/format'
import { ACCEPTED_EXTENSIONS, hasAcceptedExtension } from '../../lib/upload'
import { Button, ProgressBar } from '../ui'

const ACCEPT = ACCEPTED_EXTENSIONS.join(',')
/** Uploads at the same time; the rest wait their turn. */
const PARALLEL = 2

type UploadState =
  | { kind: 'queued' }
  | { kind: 'uploading'; progress: number }
  | { kind: 'processing' } // bytes sent, the server is extracting and chunking
  | { kind: 'done' }
  | { kind: 'error'; message: string }

export interface UploadItem {
  id: string
  file: File
  state: UploadState
}

function uploadError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 409) return 'Already in this workspace (same content).'
    return error.message
  }
  return 'The upload failed. Try again.'
}

/** Drag-and-drop (or pick) several files; each gets its own progress bar and result. */
export function UploadPanel({ workspaceId }: { workspaceId: string }) {
  const client = useQueryClient()
  const [items, setItems] = useState<UploadItem[]>([])
  const [dragging, setDragging] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const controllers = useRef(new Map<string, AbortController>())

  const queue = useRef<UploadItem[]>([])
  const running = useRef(0)

  const update = (id: string, state: UploadState) =>
    setItems((all) => all.map((item) => (item.id === id ? { ...item, state } : item)))

  /** Start queued uploads while fewer than PARALLEL are running. */
  const pump = () => {
    while (running.current < PARALLEL && queue.current.length > 0) {
      const item = queue.current.shift()!
      running.current += 1
      const controller = new AbortController()
      controllers.current.set(item.id, controller)
      update(item.id, { kind: 'uploading', progress: 0 })
      uploadDocument(
        workspaceId,
        item.file,
        (fraction) =>
          update(item.id, fraction >= 1 ? { kind: 'processing' } : { kind: 'uploading', progress: fraction }),
        controller.signal,
      )
        .then((document) => {
          update(item.id, { kind: 'done' })
          client.setQueryData<DocumentInfo[]>(keys.documents(workspaceId), (old) => [
            document,
            ...(old ?? []).filter((d) => d.id !== document.id),
          ])
          void client.invalidateQueries({ queryKey: keys.documents(workspaceId) })
        })
        .catch((error: unknown) => {
          if (error instanceof DOMException && error.name === 'AbortError') {
            setItems((all) => all.filter((i) => i.id !== item.id))
          } else {
            update(item.id, { kind: 'error', message: uploadError(error) })
          }
        })
        .finally(() => {
          refreshUsage(client)
          controllers.current.delete(item.id)
          running.current -= 1
          pump()
        })
    }
  }

  // Leaving the page cancels uploads in flight and drops the waiting ones.
  useEffect(() => {
    const map = controllers.current
    const pending = queue
    return () => {
      pending.current = []
      map.forEach((c) => c.abort())
    }
  }, [])

  const dismiss = (id: string) => {
    queue.current = queue.current.filter((i) => i.id !== id)
    setItems((all) => all.filter((i) => i.id !== id))
  }

  const addFiles = (files: FileList | File[]) => {
    const added: UploadItem[] = Array.from(files).map((file) => ({
      id: crypto.randomUUID(),
      file,
      state: hasAcceptedExtension(file.name)
        ? { kind: 'queued' }
        : { kind: 'error', message: 'Not a supported type. Use PDF, Word, PowerPoint, Excel, Markdown or plain text.' },
    }))
    if (added.length === 0) return
    setItems((all) => [...added, ...all])
    queue.current.push(...added.filter((i) => i.state.kind === 'queued'))
    pump()
  }

  const onDrop = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files)
  }

  const finished = items.filter((i) => i.state.kind === 'done' || i.state.kind === 'error')

  return (
    <section aria-labelledby="upload-heading" className="space-y-3">
      <h2 id="upload-heading" className="sr-only">
        Upload files
      </h2>
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false)
        }}
        onDrop={onDrop}
        data-testid="dropzone"
        className={cn(
          'flex flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed px-6 py-8 text-center transition-colors',
          dragging ? 'border-accent-500 bg-accent-50' : 'border-slate-300 bg-white',
        )}
      >
        <UploadCloud className={cn('size-8', dragging ? 'text-accent-600' : 'text-slate-400')} aria-hidden />
        <p className="text-sm text-slate-700">
          <span className="font-medium">Drop files here</span> or{' '}
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="font-medium text-accent-600 hover:underline"
          >
            choose files
          </button>
        </p>
        <p className="text-xs text-slate-500">PDF, Word, PowerPoint, Excel, Markdown or plain text. Several at once is fine.</p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          aria-label="Choose files to upload"
          onChange={(e) => {
            if (e.target.files) addFiles(e.target.files)
            e.target.value = ''
          }}
        />
      </div>

      {items.length > 0 && (
        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2">
            <span className="text-xs font-medium text-slate-500">Uploads</span>
            {finished.length > 0 && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setItems((all) => all.filter((i) => !finished.includes(i)))}
              >
                Clear finished
              </Button>
            )}
          </div>
          <ul className="divide-y divide-slate-100">
            {items.map((item) => (
              <UploadRow
                key={item.id}
                item={item}
                onCancel={() => controllers.current.get(item.id)?.abort()}
                onDismiss={() => dismiss(item.id)}
              />
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function UploadRow({
  item,
  onCancel,
  onDismiss,
}: {
  item: UploadItem
  onCancel: () => void
  onDismiss: () => void
}) {
  const { state, file } = item
  return (
    <li className="flex items-center gap-3 px-4 py-2.5" data-testid="upload-row">
      <FileUp className="size-4 shrink-0 text-slate-400" aria-hidden />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-3">
          <span className="truncate text-sm font-medium text-slate-800">{file.name}</span>
          <span className="shrink-0 text-xs text-slate-500">{formatBytes(file.size)}</span>
        </div>
        {state.kind === 'queued' && <p className="text-xs text-slate-500">Waiting…</p>}
        {state.kind === 'uploading' && (
          <div className="mt-1.5">
            <ProgressBar value={state.progress} label={`Uploading ${file.name}`} />
          </div>
        )}
        {state.kind === 'processing' && (
          <div className="mt-1.5 space-y-1">
            <ProgressBar value={null} label={`Processing ${file.name}`} />
            <p className="text-xs text-slate-500">Extracting text…</p>
          </div>
        )}
        {state.kind === 'done' && (
          <p className="flex items-center gap-1 text-xs text-emerald-700">
            <CheckCircle2 className="size-3.5" aria-hidden /> Uploaded. Indexing continues below.
          </p>
        )}
        {state.kind === 'error' && (
          <p role="alert" className="flex items-center gap-1 text-xs text-red-700">
            <XCircle className="size-3.5 shrink-0" aria-hidden /> {state.message}
          </p>
        )}
      </div>
      {state.kind === 'uploading' || state.kind === 'queued' ? (
        <button
          type="button"
          onClick={state.kind === 'queued' ? onDismiss : onCancel}
          className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          aria-label={`Cancel upload of ${file.name}`}
        >
          <X className="size-4" />
        </button>
      ) : state.kind === 'done' || state.kind === 'error' ? (
        <button
          type="button"
          onClick={onDismiss}
          className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          aria-label={`Dismiss ${file.name}`}
        >
          <X className="size-4" />
        </button>
      ) : null}
    </li>
  )
}
