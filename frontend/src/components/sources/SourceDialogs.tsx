import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'

import type { Source } from '../../api/client'
import { useCreateSource, useSyncSource, useUpdateSource } from '../../api/hooks'
import { DEFAULT_GLOBS, parseGlobs } from '../../lib/globs'
import { Button, Dialog, Field } from '../ui'

function GlobsField({
  value,
  onChange,
}: {
  value: string
  onChange: (value: string) => void
}) {
  return (
    <div className="space-y-1.5">
      <label htmlFor="source-globs" className="block text-sm font-medium text-slate-800">
        Files to include
      </label>
      <textarea
        id="source-globs"
        rows={3}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-describedby="source-globs-hint"
        className="block w-full rounded-md border border-slate-300 bg-white px-3 py-2 font-mono text-sm shadow-sm focus:border-accent-500"
      />
      <p id="source-globs-hint" className="text-xs text-slate-500">
        One pattern per line. <code className="font-mono">**</code> matches any folders, e.g.{' '}
        <code className="font-mono">docs/**/*.md</code>. Markdown, text and code files are read.
      </p>
    </div>
  )
}

export function AddSourceDialog({
  workspaceId,
  open,
  onOpenChange,
}: {
  workspaceId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const create = useCreateSource(workspaceId)
  const [repository, setRepository] = useState('')
  const [ref, setRef] = useState('')
  const [globs, setGlobs] = useState(DEFAULT_GLOBS.join('\n'))

  const close = (next: boolean) => {
    onOpenChange(next)
    if (!next) {
      create.reset()
      setRepository('')
      setRef('')
      setGlobs(DEFAULT_GLOBS.join('\n'))
    }
  }

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    const patterns = parseGlobs(globs)
    create.mutate(
      {
        repository: repository.trim(),
        ref: ref.trim() || null,
        include_globs: patterns.length ? patterns : DEFAULT_GLOBS,
      },
      {
        onSuccess: (source) => {
          toast.success(`Added ${source.repository}. The first sync has started.`)
          close(false)
        },
      },
    )
  }

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title="Add a GitHub repository"
      description="Public repositories only. Files are synced by commit, so later syncs process only what changed."
    >
      <form onSubmit={onSubmit} className="space-y-4">
        <Field
          label="Repository"
          required
          autoFocus
          placeholder="owner/name or https://github.com/owner/name"
          value={repository}
          onChange={(e) => setRepository(e.target.value)}
        />
        <Field
          label="Branch, tag or commit"
          placeholder="Default branch"
          value={ref}
          onChange={(e) => setRef(e.target.value)}
          hint="Leave empty to follow the repository's default branch."
        />
        <GlobsField value={globs} onChange={setGlobs} />
        {create.isError && (
          <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
            {create.error.message}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={() => close(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={!repository.trim()}>
            Add and sync
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

export function EditSourceDialog({
  workspaceId,
  source,
  open,
  onOpenChange,
}: {
  workspaceId: string
  source: Source
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const update = useUpdateSource(workspaceId)
  const sync = useSyncSource(workspaceId)
  const [ref, setRef] = useState(source.ref)
  const [globs, setGlobs] = useState(source.include_globs.join('\n'))

  const close = (next: boolean) => {
    onOpenChange(next)
    if (!next) {
      update.reset()
      setRef(source.ref)
      setGlobs(source.include_globs.join('\n'))
    }
  }

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    const patterns = parseGlobs(globs)
    update.mutate(
      { id: source.id, body: { ref: ref.trim() || null, include_globs: patterns.length ? patterns : null } },
      {
        onSuccess: () => {
          close(false)
          sync.mutate(source.id, {
            onSuccess: () => toast.success('Saved. Syncing with the new settings.'),
            onError: (error) => toast.error(`Saved, but the sync did not start: ${error.message}`),
          })
        },
      },
    )
  }

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title={`Edit ${source.repository}`}
      description="Saving starts a sync: new matches are added, files that no longer match are removed."
    >
      <form onSubmit={onSubmit} className="space-y-4">
        <Field label="Branch, tag or commit" required value={ref} onChange={(e) => setRef(e.target.value)} />
        <GlobsField value={globs} onChange={setGlobs} />
        {update.isError && (
          <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
            {update.error.message}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button onClick={() => close(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={update.isPending}>
            Save and sync
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
