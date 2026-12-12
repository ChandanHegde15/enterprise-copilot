import { Eye, FileText, GitBranch, Plus } from 'lucide-react'
import { useState } from 'react'

import { useDocuments, useSources, useUsage } from '../api/hooks'
import { useWorkspace, VIEWER_REASON } from '../components/workspace'
import { DocumentsTable } from '../components/sources/DocumentsTable'
import { SourceCard } from '../components/sources/SourceCard'
import { AddSourceDialog } from '../components/sources/SourceDialogs'
import { UploadPanel } from '../components/sources/UploadPanel'
import { UsageBar } from '../components/sources/UsageBar'
import { Button, EmptyState, ErrorNotice, ExplainedDisabled, Skeleton } from '../components/ui'

export function SourcesPage() {
  const { workspace, canContribute } = useWorkspace()
  const documents = useDocuments(workspace.id)
  const sources = useSources(workspace.id)
  const usage = useUsage()
  const [adding, setAdding] = useState(false)
  const maxSources = usage.data?.sources_per_workspace
  const sourcesFull = maxSources !== undefined && (sources.data?.length ?? 0) >= maxSources
  const addButton = (
    <Button
      size="sm"
      icon={<Plus className="size-4" />}
      onClick={() => setAdding(true)}
      disabled={sourcesFull || !canContribute}
    >
      Add GitHub repository
    </Button>
  )

  return (
    <div className="mx-auto max-w-5xl space-y-8 px-6 py-8">
      <header>
        <h1 className="text-xl font-semibold tracking-tight text-slate-900">Sources &amp; documents</h1>
        <p className="mt-1 text-sm text-slate-600">
          Everything here is searchable by members of <strong className="font-medium">{workspace.name}</strong>,
          and only by them.
        </p>
      </header>

      <UsageBar isOwner={workspace.role === 'owner'} />

      {canContribute ? (
        <UploadPanel workspaceId={workspace.id} />
      ) : (
        <p className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600">
          <Eye className="size-4 shrink-0 text-slate-400" aria-hidden />
          You are a viewer here: you can read every document and ask questions. Ask an admin or the
          owner if you need to add files.
        </p>
      )}

      <section aria-labelledby="sources-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h2 id="sources-heading" className="text-sm font-semibold text-slate-900">
              Repositories
            </h2>
            <p className="text-xs text-slate-500">Public GitHub repositories, synced by commit.</p>
          </div>
          {!canContribute ? (
            <ExplainedDisabled reason={VIEWER_REASON}>{addButton}</ExplainedDisabled>
          ) : sourcesFull ? (
            <ExplainedDisabled
              reason={`A workspace can have up to ${maxSources} repositories in this demo. Delete one to add another.`}
            >
              {addButton}
            </ExplainedDisabled>
          ) : (
            addButton
          )}
        </div>
        {sources.isPending ? (
          <Skeleton className="h-20 w-full" />
        ) : sources.isError ? (
          <ErrorNotice message={sources.error.message} onRetry={() => void sources.refetch()} />
        ) : sources.data.length === 0 ? (
          <EmptyState icon={<GitBranch className="size-5" />} title="No repositories yet">
            Add a public repository to keep its docs in sync. Only files that change are processed
            again.
          </EmptyState>
        ) : (
          <div className="space-y-3">
            {sources.data.map((source) => (
              <SourceCard key={source.id} workspaceId={workspace.id} source={source} />
            ))}
          </div>
        )}
      </section>

      <section aria-labelledby="documents-heading" className="space-y-3">
        <h2 id="documents-heading" className="text-sm font-semibold text-slate-900">
          Documents
        </h2>
        {documents.isPending ? (
          <div className="space-y-2">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </div>
        ) : documents.isError ? (
          <ErrorNotice message={documents.error.message} onRetry={() => void documents.refetch()} />
        ) : documents.data.length === 0 ? (
          <EmptyState icon={<FileText className="size-5" />} title="No documents yet">
            Upload a PDF, Office or text file above, or add a repository. Files become searchable
            once they show as Indexed.
          </EmptyState>
        ) : (
          <DocumentsTable
            workspaceId={workspace.id}
            documents={documents.data}
            sources={sources.data ?? []}
          />
        )}
      </section>

      <AddSourceDialog workspaceId={workspace.id} open={adding} onOpenChange={setAdding} />
    </div>
  )
}
