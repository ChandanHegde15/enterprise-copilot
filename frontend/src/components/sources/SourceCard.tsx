import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ExternalLink,
  GitBranch,
  Loader2,
  Pencil,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { useState, type ReactElement } from 'react'
import { toast } from 'sonner'

import type { Source, SyncSummary } from '../../api/client'
import { useDeleteSource, useSyncSource, useUpdateSource } from '../../api/hooks'
import { formatDateTime, formatDue, formatRelative, plural } from '../../lib/format'
import { useWorkspace, VIEWER_REASON } from '../workspace'
import { Badge, Button, ConfirmDialog, ExplainedDisabled, Switch, Tooltip } from '../ui'
import { EditSourceDialog } from './SourceDialogs'

function isSummary(value: unknown): value is SyncSummary {
  return typeof value === 'object' && value !== null && 'counts' in value
}

function SourceStatusBadge({ source }: { source: Source }) {
  if (source.status === 'syncing') {
    return (
      <Badge tone="info" icon={<Loader2 className="size-3 animate-spin" aria-hidden />}>
        Syncing
      </Badge>
    )
  }
  if (source.status === 'failed') {
    return (
      <Badge tone="danger" icon={<AlertTriangle className="size-3" aria-hidden />}>
        Sync failed
      </Badge>
    )
  }
  return (
    <Badge tone="success" icon={<CheckCircle2 className="size-3" aria-hidden />}>
      Synced
    </Badge>
  )
}

/** "+3 added ~2 changed −1 removed", with the file lists and skip reasons on demand. */
export function SyncDiff({ summary }: { summary: SyncSummary }) {
  const [open, setOpen] = useState(false)
  const { counts } = summary
  const nothing = counts.added + counts.changed + counts.removed === 0
  const lists: { label: string; tone: string; paths: string[]; total: number }[] = [
    { label: 'Added', tone: 'text-emerald-700', paths: summary.added, total: counts.added },
    { label: 'Changed', tone: 'text-amber-700', paths: summary.changed, total: counts.changed },
    { label: 'Removed', tone: 'text-red-700', paths: summary.removed, total: counts.removed },
  ]
  const hasDetails = !nothing || counts.skipped > 0

  return (
    <div className="text-xs">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1" data-testid="sync-diff">
        <span className="text-emerald-700">+{counts.added} added</span>
        <span className="text-amber-700">~{counts.changed} changed</span>
        <span className="text-red-700">−{counts.removed} removed</span>
        <span className="text-slate-500">{counts.unchanged} unchanged</span>
        {counts.skipped > 0 && <span className="text-slate-500">{counts.skipped} skipped</span>}
        {hasDetails && (
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="inline-flex items-center gap-0.5 font-medium text-accent-600 hover:underline"
          >
            {open ? 'Hide files' : 'Show files'}
            <ChevronDown className={`size-3.5 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden />
          </button>
        )}
      </div>
      {open && (
        <div className="mt-2 space-y-2 rounded-md bg-slate-50 p-3">
          {lists
            .filter((l) => l.total > 0)
            .map((l) => (
              <div key={l.label}>
                <p className={`font-medium ${l.tone}`}>{l.label}</p>
                <ul className="mt-0.5 space-y-0.5 font-mono text-slate-700">
                  {l.paths.map((p) => (
                    <li key={p} className="truncate">{p}</li>
                  ))}
                </ul>
                {l.total > l.paths.length && (
                  <p className="text-slate-500">and {l.total - l.paths.length} more</p>
                )}
              </div>
            ))}
          {summary.skipped.length > 0 && (
            <div>
              <p className="font-medium text-slate-700">Skipped</p>
              <ul className="mt-0.5 space-y-0.5">
                {summary.skipped.map((s) => (
                  <li key={s.path} className="flex gap-2">
                    <span className="truncate font-mono text-slate-700">{s.path}</span>
                    <span className="shrink-0 text-slate-500">— {s.reason}</span>
                  </li>
                ))}
              </ul>
              {counts.skipped > summary.skipped.length && (
                <p className="text-slate-500">and {counts.skipped - summary.skipped.length} more</p>
              )}
            </div>
          )}
          {nothing && counts.skipped === 0 && <p className="text-slate-500">No files changed.</p>}
        </div>
      )}
    </div>
  )
}

export function SourceCard({ workspaceId, source }: { workspaceId: string; source: Source }) {
  const { me, isAdmin, canContribute } = useWorkspace()
  const sync = useSyncSource(workspaceId)
  const remove = useDeleteSource(workspaceId)
  const update = useUpdateSource(workspaceId)
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)

  const syncing = source.status === 'syncing'
  const mayManage = canContribute && (isAdmin || source.created_by === me.id)
  const summary = isSummary(source.last_sync) ? source.last_sync : null
  const manageReason = canContribute
    ? 'Only the member who added this repository, an admin or the owner can change it.'
    : VIEWER_REASON
  const busyReason = 'Wait for the sync to finish.'

  const onSync = () =>
    sync.mutate(source.id, {
      onSuccess: () => toast.info(`Syncing ${source.repository}`),
      onError: (error) => toast.error(error.message),
    })

  const onDelete = () =>
    remove.mutate(source.id, {
      onSuccess: () => {
        setConfirming(false)
        toast.success(`Removed ${source.repository} and its files`)
      },
      onError: (error) => {
        setConfirming(false)
        toast.error(error.message)
      },
    })

  const onAutoSync = (next: boolean) =>
    update.mutate(
      { id: source.id, body: { auto_sync: next } },
      {
        onSuccess: () =>
          toast.success(next ? `${source.repository} will now sync automatically` : `Automatic sync is off for ${source.repository}`),
        onError: (error) => toast.error(error.message),
      },
    )

  const guarded = (button: ReactElement, needsManager: boolean) => {
    if (!canContribute) return <ExplainedDisabled reason={VIEWER_REASON}>{button}</ExplainedDisabled>
    if (needsManager && !mayManage) return <ExplainedDisabled reason={manageReason}>{button}</ExplainedDisabled>
    if (syncing) return <ExplainedDisabled reason={busyReason}>{button}</ExplainedDisabled>
    return button
  }

  return (
    <article data-testid="source-card" className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <GitBranch className="size-4 shrink-0 text-slate-500" aria-hidden />
            <a
              href={source.url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 truncate font-medium text-slate-900 hover:underline"
            >
              {source.repository}
              <ExternalLink className="size-3 text-slate-400" aria-label="(opens GitHub)" />
            </a>
            <SourceStatusBadge source={source} />
          </div>
          <p className="mt-1 text-xs text-slate-500">
            <span className="font-mono">{source.ref}</span>
            {' · '}
            <span className="font-mono">{source.include_globs.join(', ')}</span>
            {' · '}
            {plural(source.file_count, 'file')}
            {source.last_commit_sha && (
              <>
                {' · commit '}
                <span className="font-mono">{source.last_commit_sha.slice(0, 7)}</span>
              </>
            )}
            {source.last_synced_at && (
              <>
                {' · '}
                <Tooltip content={formatDateTime(source.last_synced_at)}>
                  <span>synced {formatRelative(source.last_synced_at)}</span>
                </Tooltip>
              </>
            )}
          </p>
        </div>
        <div className="flex items-center gap-1">
          {guarded(
            <Button
              size="sm"
              icon={<RefreshCw className="size-3.5" />}
              onClick={onSync}
              loading={sync.isPending}
              disabled={syncing || !canContribute}
            >
              {source.status === 'failed' ? 'Retry sync' : 'Sync now'}
            </Button>,
            false,
          )}
          {guarded(
            <Button
              size="sm"
              variant="ghost"
              aria-label={`Edit ${source.repository}`}
              icon={<Pencil className="size-4" />}
              onClick={() => setEditing(true)}
              disabled={!mayManage || syncing}
            />,
            true,
          )}
          {guarded(
            <Button
              size="sm"
              variant="ghost"
              aria-label={`Remove ${source.repository}`}
              icon={<Trash2 className="size-4" />}
              onClick={() => setConfirming(true)}
              disabled={!mayManage || syncing}
            />,
            true,
          )}
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-slate-600">
        <Switch
          checked={source.auto_sync ?? false}
          onChange={onAutoSync}
          disabled={!mayManage || update.isPending}
          label={`Sync ${source.repository} automatically`}
          title={mayManage ? undefined : manageReason}
        />
        <span>
          Sync automatically
          {source.auto_sync && source.next_auto_sync_at && (
            <span className="text-slate-500">
              {' · next '}
              <Tooltip content={`${formatDateTime(source.next_auto_sync_at)} (runs while the server is awake)`}>
                <span>{formatDue(source.next_auto_sync_at)}</span>
              </Tooltip>
            </span>
          )}
        </span>
      </div>

      <div className="mt-3">
        {syncing ? (
          <p className="flex items-center gap-1.5 text-xs text-accent-700" aria-live="polite">
            <Loader2 className="size-3.5 animate-spin" aria-hidden />
            Fetching the commit and processing changed files…
          </p>
        ) : source.status === 'failed' ? (
          <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-xs text-red-800">
            {source.error ?? 'The sync failed.'}
          </p>
        ) : summary ? (
          <SyncDiff summary={summary} />
        ) : null}
      </div>

      <EditSourceDialog
        key={`${source.ref}|${source.include_globs.join(',')}`}
        workspaceId={workspaceId}
        source={source}
        open={editing}
        onOpenChange={setEditing}
      />
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Remove ${source.repository}?`}
        description={`All ${plural(source.file_count, 'file')} from this repository are deleted from the workspace, with their passages and search index entries.`}
        confirmLabel="Remove repository"
        onConfirm={onDelete}
        pending={remove.isPending}
      />
    </article>
  )
}
