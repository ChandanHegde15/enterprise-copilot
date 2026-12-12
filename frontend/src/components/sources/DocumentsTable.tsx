import { AlertTriangle, CheckCircle2, FileText, GitBranch, Loader2, RotateCcw, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { toast } from 'sonner'

import type { DocumentInfo, Source } from '../../api/client'
import { useDeleteDocument, useReindexDocument } from '../../api/hooks'
import { cn } from '../../lib/cn'
import { formatBytes, formatDateTime, formatRelative, plural } from '../../lib/format'
import { useWorkspace, VIEWER_REASON } from '../workspace'
import { Badge, Button, ConfirmDialog, ExplainedDisabled, Tooltip } from '../ui'

export function DocumentStatusBadge({ document }: { document: DocumentInfo }) {
  switch (document.status) {
    case 'processing':
    case 'ready':
      return (
        <Badge tone="info" icon={<Loader2 className="size-3 animate-spin" aria-hidden />}>
          Indexing
        </Badge>
      )
    case 'indexed':
      return (
        <Badge tone="success" icon={<CheckCircle2 className="size-3" aria-hidden />}>
          Indexed
        </Badge>
      )
    case 'failed':
      return (
        <Badge tone="danger" icon={<AlertTriangle className="size-3" aria-hidden />}>
          Failed
        </Badge>
      )
  }
}

type Filter = 'all' | 'uploaded' | 'repositories'

export function DocumentsTable({
  workspaceId,
  documents,
  sources,
}: {
  workspaceId: string
  documents: DocumentInfo[]
  sources: Source[]
}) {
  const [filter, setFilter] = useState<Filter>('all')
  const sourceNames = useMemo(() => new Map(sources.map((s) => [s.id, s.repository])), [sources])

  const uploaded = documents.filter((d) => d.source_id === null)
  const synced = documents.filter((d) => d.source_id !== null)
  const shown = filter === 'all' ? documents : filter === 'uploaded' ? uploaded : synced
  const indexing = documents.filter((d) => d.status === 'processing' || d.status === 'ready').length

  const tabs: { id: Filter; label: string; count: number }[] = [
    { id: 'all', label: 'All', count: documents.length },
    { id: 'uploaded', label: 'Uploaded', count: uploaded.length },
    { id: 'repositories', label: 'From repositories', count: synced.length },
  ]

  return (
    <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2">
        <div role="tablist" aria-label="Filter documents" className="flex gap-1">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={filter === tab.id}
              onClick={() => setFilter(tab.id)}
              className={cn(
                'rounded-md px-2.5 py-1 text-sm',
                filter === tab.id ? 'bg-slate-900 text-slate-50' : 'text-slate-600 hover:bg-slate-100',
              )}
            >
              {tab.label} <span className="opacity-70">{tab.count}</span>
            </button>
          ))}
        </div>
        {indexing > 0 && (
          <span className="flex items-center gap-1.5 text-xs text-accent-700" aria-live="polite">
            <Loader2 className="size-3.5 animate-spin" aria-hidden />
            Indexing {plural(indexing, 'document')}…
          </span>
        )}
      </div>

      {shown.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-slate-500">No documents in this view.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium text-slate-500">
              <tr>
                <th scope="col" className="px-4 py-2 font-medium">Name</th>
                <th scope="col" className="px-4 py-2 font-medium">Status</th>
                <th scope="col" className="hidden px-4 py-2 font-medium md:table-cell">Size</th>
                <th scope="col" className="hidden px-4 py-2 font-medium lg:table-cell">Added</th>
                <th scope="col" className="px-4 py-2 text-right font-medium">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {shown.map((document) => (
                <DocumentRow
                  key={document.id}
                  workspaceId={workspaceId}
                  document={document}
                  repository={document.source_id ? sourceNames.get(document.source_id) : undefined}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function DocumentRow({
  workspaceId,
  document,
  repository,
}: {
  workspaceId: string
  document: DocumentInfo
  repository: string | undefined
}) {
  const { me, isAdmin, canContribute } = useWorkspace()
  const reindex = useReindexDocument(workspaceId)
  const remove = useDeleteDocument(workspaceId)
  const [confirming, setConfirming] = useState(false)

  const synced = document.source_id !== null
  const mayDelete = canContribute && (isAdmin || document.uploaded_by === me.id)
  const details = [
    document.page_count !== null ? plural(document.page_count, 'page') : null,
    document.status === 'indexed' || document.chunk_count > 0 ? plural(document.chunk_count, 'passage') : null,
  ].filter(Boolean)

  const onRetry = () =>
    reindex.mutate(document.id, {
      onSuccess: () => toast.info(`Indexing ${document.filename} again`),
      onError: (error) => toast.error(error.message),
    })

  const onDelete = () =>
    remove.mutate(document.id, {
      onSuccess: () => {
        setConfirming(false)
        toast.success(`Deleted ${document.filename}`)
      },
      onError: (error) => {
        setConfirming(false)
        toast.error(error.message)
      },
    })

  let deleteButton = (
    <Button
      size="sm"
      variant="ghost"
      aria-label={`Delete ${document.filename}`}
      icon={<Trash2 className="size-4" />}
      onClick={() => setConfirming(true)}
      disabled={!mayDelete || synced}
    />
  )
  if (synced) {
    deleteButton = (
      <ExplainedDisabled reason="Files from a repository follow the repository: remove the file there and sync, or delete the source.">
        {deleteButton}
      </ExplainedDisabled>
    )
  } else if (!mayDelete) {
    deleteButton = (
      <ExplainedDisabled
        reason={
          canContribute
            ? 'Only the person who uploaded this file, an admin or the owner can delete it.'
            : VIEWER_REASON
        }
      >
        {deleteButton}
      </ExplainedDisabled>
    )
  }

  return (
    <tr data-testid="document-row" className="align-top">
      <td className="w-full max-w-0 px-4 py-3">
        <div className="flex items-start gap-2.5">
          {synced ? (
            <GitBranch className="mt-0.5 size-4 shrink-0 text-slate-400" aria-label="From a repository" />
          ) : (
            <FileText className="mt-0.5 size-4 shrink-0 text-slate-400" aria-label="Uploaded file" />
          )}
          <div className="min-w-0">
            <p className="truncate font-medium text-slate-900" title={document.source_path ?? document.filename}>
              {synced ? document.source_path : document.filename}
            </p>
            <p className="truncate text-xs text-slate-500">
              {[synced ? (repository ?? 'repository') : null, ...details].filter(Boolean).join(' · ')}
            </p>
            {document.status === 'failed' && (
              <p role="alert" className="mt-1 text-xs text-red-700">
                {document.error ?? 'Indexing failed.'}
              </p>
            )}
          </div>
        </div>
      </td>
      <td className="px-4 py-3 whitespace-nowrap">
        <DocumentStatusBadge document={document} />
      </td>
      <td className="hidden px-4 py-3 whitespace-nowrap text-slate-600 md:table-cell">
        {formatBytes(document.size_bytes)}
      </td>
      <td className="hidden px-4 py-3 whitespace-nowrap text-slate-600 lg:table-cell">
        <Tooltip content={formatDateTime(document.created_at)}>
          <span>{formatRelative(document.created_at)}</span>
        </Tooltip>
      </td>
      <td className="px-4 py-3">
        <div className="flex items-center justify-end gap-1">
          {document.status === 'failed' && (
            <Button
              size="sm"
              icon={<RotateCcw className="size-3.5" />}
              onClick={onRetry}
              loading={reindex.isPending}
              disabled={!canContribute}
              title={canContribute ? undefined : VIEWER_REASON}
            >
              Retry
            </Button>
          )}
          {deleteButton}
        </div>
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title={`Delete ${document.filename}?`}
          description="The file, its passages and its search index entries are removed. Past answers keep their quoted text."
          confirmLabel="Delete"
          onConfirm={onDelete}
          pending={remove.isPending}
        />
      </td>
    </tr>
  )
}
