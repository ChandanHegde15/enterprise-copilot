import { FileText, X } from 'lucide-react'
import { useEffect } from 'react'

import { ApiError, type Citation } from '../../api/client'
import { usePassage } from '../../api/hooks'
import { citationLocation } from '../../lib/answers'
import { highlightSegments } from '../../lib/quote'
import { ErrorNotice, Skeleton } from '../ui'

function Highlighted({ text, quote }: { text: string; quote: string }) {
  return (
    <>
      {highlightSegments(text, quote).map((segment, index) =>
        segment.highlight ? (
          <mark key={index} className="rounded-sm bg-amber-200/80 px-0.5 text-slate-900">
            {segment.text}
          </mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  )
}

/**
 * The cited passage in context: file, page or heading, the passage with the quote highlighted,
 * and the passages just before and after it. Esc closes it.
 */
export function EvidencePanel({
  workspaceId,
  citation,
  onClose,
}: {
  workspaceId: string
  citation: Citation
  onClose: () => void
}) {
  const passage = usePassage(workspaceId, citation.document_id, citation.chunk_id)
  const deleted = citation.chunk_id === null || citation.document_id === null

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const gone = passage.error instanceof ApiError && passage.error.status === 404

  return (
    <aside
      aria-label={`Source ${citation.number}`}
      data-testid="evidence-panel"
      className="flex h-full flex-col border-l border-slate-200 bg-white"
    >
      <header className="flex items-start justify-between gap-3 border-b border-slate-200 px-5 py-4">
        <div className="min-w-0">
          <p className="text-xs font-semibold tracking-wide text-accent-700 uppercase">
            Source [{citation.number}]
          </p>
          <h2 className="mt-1 flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <FileText className="size-4 shrink-0 text-slate-400" aria-hidden />
            <span className="truncate">{citation.filename}</span>
          </h2>
          <p className="mt-0.5 text-xs text-slate-500">
            {[citation.page !== null ? `Page ${citation.page}` : null, citation.heading]
              .filter(Boolean)
              .join(' · ') || citationLocation(citation)}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close source panel"
          className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
        >
          <X className="size-4" />
        </button>
      </header>

      <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-sm leading-relaxed">
        {deleted || gone ? (
          <>
            <p className="rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-600">
              This document has been deleted from the workspace since the answer was given. The
              quoted text was saved with the answer:
            </p>
            <blockquote className="border-l-2 border-amber-300 pl-3 text-slate-800">
              “{citation.quote}”
            </blockquote>
          </>
        ) : passage.isPending ? (
          <div className="space-y-2">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-11/12" />
            <Skeleton className="h-4 w-4/5" />
          </div>
        ) : passage.isError ? (
          <ErrorNotice message={passage.error.message} onRetry={() => void passage.refetch()} />
        ) : (
          <>
            {passage.data.before.map((chunk) => (
              <p key={chunk.id} className="whitespace-pre-line text-slate-400">
                {chunk.text}
              </p>
            ))}
            <p
              data-testid="cited-passage"
              className="rounded-md bg-accent-50/60 px-3 py-2 whitespace-pre-line text-slate-800 ring-1 ring-accent-100"
            >
              <Highlighted text={passage.data.chunk.text} quote={citation.quote} />
            </p>
            {passage.data.after.map((chunk) => (
              <p key={chunk.id} className="whitespace-pre-line text-slate-400">
                {chunk.text}
              </p>
            ))}
          </>
        )}
      </div>
    </aside>
  )
}
