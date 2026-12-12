import {
  AlertTriangle,
  ChevronDown,
  FileQuestion,
  MessageSquareText,
  Quote,
  ThumbsDown,
  ThumbsUp,
  WifiOff,
} from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { toast } from 'sonner'

import type { Citation, Message } from '../../api/client'
import { useFeedback } from '../../api/hooks'
import {
  citationLocation,
  fallbackExplanation,
  formatLatency,
  insufficientExplanation,
} from '../../lib/answers'
import { cn } from '../../lib/cn'
import { Button, Tooltip } from '../ui'

export function CitationChip({
  citation,
  active,
  onOpen,
}: {
  citation: Citation
  active: boolean
  onOpen: (citation: Citation) => void
}) {
  return (
    <Tooltip
      content={
        <span className="block space-y-1">
          <span className="block font-medium">{citationLocation(citation)}</span>
          <span className="block text-slate-300">“{citation.quote}”</span>
        </span>
      }
    >
      <button
        type="button"
        onClick={() => onOpen(citation)}
        aria-label={`Source ${citation.number}: ${citationLocation(citation)}`}
        aria-pressed={active}
        className={cn(
          'mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded px-1 align-baseline text-[11px] font-semibold',
          'ring-1 ring-inset transition-colors',
          active
            ? 'bg-accent-600 text-on-accent ring-accent-600'
            : 'bg-accent-50 text-accent-700 ring-accent-200 hover:bg-accent-100',
        )}
      >
        {citation.number}
      </button>
    </Tooltip>
  )
}

interface ClaimLike {
  text: string
  sources: number[]
}

function Chips({
  sources,
  byNumber,
  activeCitation,
  onOpenCitation,
}: {
  sources: number[]
  byNumber: Map<number, Citation>
  activeCitation: number | null
  onOpenCitation: (citation: Citation) => void
}) {
  return (
    <>
      {sources.map((n) => {
        const citation = byNumber.get(n)
        return citation ? (
          <CitationChip key={n} citation={citation} active={activeCitation === n} onOpen={onOpenCitation} />
        ) : null
      })}
    </>
  )
}

/** A generated answer: one point as a sentence, several as a list, each with its sources. */
export function ClaimList({
  claims,
  citations,
  activeCitation,
  onOpenCitation,
}: {
  claims: ClaimLike[]
  citations: Citation[]
  activeCitation: number | null
  onOpenCitation: (citation: Citation) => void
}) {
  const byNumber = new Map(citations.map((c) => [c.number, c]))
  if (claims.length === 1) {
    return (
      <p className="leading-relaxed text-slate-800">
        {claims[0].text}
        <Chips sources={claims[0].sources} byNumber={byNumber} activeCitation={activeCitation} onOpenCitation={onOpenCitation} />
      </p>
    )
  }
  return (
    <ul data-testid="answer-points" className="list-disc space-y-1.5 pl-5 leading-relaxed text-slate-800 marker:text-accent-500">
      {claims.map((claim, index) => (
        <li key={index}>
          {claim.text}
          <Chips sources={claim.sources} byNumber={byNumber} activeCitation={activeCitation} onOpenCitation={onOpenCitation} />
        </li>
      ))}
    </ul>
  )
}

/** A passage-only answer: each quoted sentence as a card with where it comes from. */
function QuoteCards({
  message,
  activeCitation,
  onOpenCitation,
}: {
  message: Message
  activeCitation: number | null
  onOpenCitation: (citation: Citation) => void
}) {
  const byNumber = new Map(message.citations.map((c) => [c.number, c]))
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium tracking-wide text-slate-500 uppercase">From your documents</p>
      {message.claims.map((claim, index) => {
        const source = byNumber.get(claim.sources[0])
        return (
          <blockquote
            key={index}
            data-testid="quote-card"
            className="rounded-r-md border-l-4 border-accent-400 bg-slate-50 py-2 pr-3 pl-3"
          >
            <p className="leading-relaxed text-slate-800">
              “{claim.text}”
              <Chips sources={claim.sources} byNumber={byNumber} activeCitation={activeCitation} onOpenCitation={onOpenCitation} />
            </p>
            {source && <footer className="mt-1 text-xs text-slate-500">{citationLocation(source)}</footer>}
          </blockquote>
        )
      })}
    </div>
  )
}

function Notice({
  tone,
  icon,
  title,
  children,
}: {
  tone: 'amber' | 'slate'
  icon: ReactNode
  title: string
  children: ReactNode
}) {
  return (
    <div
      role="status"
      className={cn(
        'flex gap-3 rounded-md border px-3 py-2.5 text-sm',
        tone === 'amber' ? 'border-amber-200 bg-amber-50 text-amber-900' : 'border-slate-200 bg-slate-50 text-slate-700',
      )}
    >
      <span className="mt-0.5 shrink-0">{icon}</span>
      <div>
        <p className="font-medium">{title}</p>
        <p className="mt-0.5">{children}</p>
      </div>
    </div>
  )
}

function FeedbackControls({
  workspaceId,
  conversationId,
  message,
}: {
  workspaceId: string
  conversationId: string
  message: Message
}) {
  const feedback = useFeedback(workspaceId, conversationId)
  const [commenting, setCommenting] = useState<1 | -1 | null>(null)
  const [comment, setComment] = useState('')

  const send = (rating: 1 | -1, text: string | null) =>
    feedback.mutate(
      { messageId: message.id, rating, comment: text },
      {
        onSuccess: () => {
          // A vote opens the comment box; only sending the comment closes it.
          if (text) {
            setCommenting(null)
            setComment('')
            toast.success('Thanks, your comment was saved.')
          }
        },
        onError: (error) => toast.error(error.message),
      },
    )

  const onRate = (rating: 1 | -1) => {
    send(rating, null)
    setCommenting(rating)
  }

  const onComment = (event: FormEvent) => {
    event.preventDefault()
    if (commenting !== null) send(commenting, comment.trim() || null)
  }

  const rated = message.feedback ?? null
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <span className="mr-1 text-xs text-slate-500">Was this helpful?</span>
        {([1, -1] as const).map((rating) => {
          const Icon = rating === 1 ? ThumbsUp : ThumbsDown
          const selected = rated === rating
          return (
            <button
              key={rating}
              type="button"
              onClick={() => onRate(rating)}
              disabled={feedback.isPending}
              aria-pressed={selected}
              aria-label={rating === 1 ? 'Helpful' : 'Not helpful'}
              className={cn(
                'rounded-md p-1.5 transition-colors disabled:opacity-50',
                selected
                  ? rating === 1
                    ? 'bg-emerald-50 text-emerald-700'
                    : 'bg-red-50 text-red-700'
                  : 'text-slate-400 hover:bg-slate-100 hover:text-slate-700',
              )}
            >
              <Icon className="size-4" />
            </button>
          )
        })}
      </div>
      {commenting !== null && (
        <form onSubmit={onComment} className="flex gap-2">
          <label className="sr-only" htmlFor={`comment-${message.id}`}>
            Comment (optional)
          </label>
          <input
            id={`comment-${message.id}`}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={1000}
            autoFocus
            placeholder={commenting === 1 ? 'What was useful? (optional)' : 'What was wrong? (optional)'}
            className="h-8 min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
          />
          <Button size="sm" type="submit" loading={feedback.isPending} disabled={!comment.trim()}>
            Send
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setCommenting(null)}>
            Skip
          </Button>
        </form>
      )}
    </div>
  )
}

function Details({ message }: { message: Message }) {
  const [open, setOpen] = useState(false)
  const rows: [string, string | null | undefined][] = [
    ['Model', message.model],
    ['Searched for', message.search_query],
    ['Search', message.search_mode],
    ['Time', formatLatency(message.latency_ms)],
    ['Prompt', message.prompt_version],
    ['Reason', message.fallback_reason],
  ]
  return (
    <div className="text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="inline-flex items-center gap-0.5 text-slate-500 hover:text-slate-800"
      >
        Details
        <ChevronDown className={cn('size-3.5 transition-transform', open && 'rotate-180')} aria-hidden />
      </button>
      {open && (
        <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 rounded-md bg-slate-50 px-3 py-2 text-slate-600">
          {rows
            .filter(([, value]) => value)
            .map(([label, value]) => (
              <div key={label} className="contents">
                <dt className="text-slate-500">{label}</dt>
                <dd className="font-mono">{value}</dd>
              </div>
            ))}
        </dl>
      )}
    </div>
  )
}

/** One assistant message: answer, or one of the "insufficient evidence" / fallback states. */
export function AnswerView({
  workspaceId,
  conversationId,
  message,
  activeCitation,
  onOpenCitation,
}: {
  workspaceId: string
  conversationId: string
  message: Message
  activeCitation: number | null
  onOpenCitation: (citation: Citation) => void
}) {
  return (
    <article
      data-testid="answer"
      data-status={message.status ?? 'answered'}
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      {message.status === 'insufficient_evidence' ? (
        <Notice tone="slate" icon={<FileQuestion className="size-4" />} title="Not enough evidence to answer">
          {insufficientExplanation(message.fallback_reason)} Try rephrasing the question, or add the
          documents that cover it.
        </Notice>
      ) : message.status === 'fallback' ? (
        <>
          {message.fallback_reason === 'llm_disabled' ? (
            // The server answers from passages by design (no hosted model): not a warning.
            <Notice tone="slate" icon={<Quote className="size-4" />} title="Answered with quoted passages">
              {fallbackExplanation(message.fallback_reason)}
            </Notice>
          ) : (
          <Notice
            tone="amber"
            icon={message.fallback_reason?.startsWith('model_') ? <WifiOff className="size-4" /> : <AlertTriangle className="size-4" />}
            title="No generated answer"
          >
            {fallbackExplanation(message.fallback_reason)}
          </Notice>
          )}
          {message.claims.length > 0 ? (
            <QuoteCards message={message} activeCitation={activeCitation} onOpenCitation={onOpenCitation} />
          ) : (
            <p className="text-sm text-slate-600">{message.content}</p>
          )}
        </>
      ) : message.claims.length > 0 ? (
        <ClaimList
          claims={message.claims}
          citations={message.citations}
          activeCitation={activeCitation}
          onOpenCitation={onOpenCitation}
        />
      ) : (
        <p className="leading-relaxed text-slate-800">{message.content}</p>
      )}

      {message.citations.length > 0 && (
        <div className="border-t border-slate-100 pt-3">
          <p className="mb-1.5 flex items-center gap-1 text-xs font-medium text-slate-500">
            <MessageSquareText className="size-3.5" aria-hidden /> Sources
          </p>
          <ol className="space-y-1">
            {message.citations.map((citation) => (
              <li key={citation.number}>
                <button
                  type="button"
                  onClick={() => onOpenCitation(citation)}
                  className={cn(
                    'flex w-full items-baseline gap-2 rounded px-1.5 py-1 text-left text-xs hover:bg-slate-50',
                    activeCitation === citation.number && 'bg-accent-50',
                  )}
                >
                  <span className="font-semibold text-accent-700">[{citation.number}]</span>
                  <span className="truncate text-slate-700">{citationLocation(citation)}</span>
                  {citation.chunk_id === null && (
                    <span className="shrink-0 text-slate-400">(document deleted)</span>
                  )}
                </button>
              </li>
            ))}
          </ol>
        </div>
      )}

      <div className="flex flex-wrap items-start justify-between gap-3 border-t border-slate-100 pt-3">
        <FeedbackControls workspaceId={workspaceId} conversationId={conversationId} message={message} />
        <Details message={message} />
      </div>
    </article>
  )
}
