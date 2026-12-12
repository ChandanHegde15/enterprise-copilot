import { FileText, History, Loader2, MessageCircleQuestion, RotateCcw, X } from 'lucide-react'
import { Dialog as RadixDialog } from 'radix-ui'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { ApiError, type AskStage, type Citation, type StreamClaim } from '../api/client'
import { useAsk, useConversation, useDocuments } from '../api/hooks'
import { AnswerView, ClaimList } from '../components/chat/AnswerView'
import { Composer } from '../components/chat/Composer'
import { ConversationList } from '../components/chat/ConversationList'
import { EvidencePanel } from '../components/chat/EvidencePanel'
import { ModelBadge } from '../components/chat/ModelDialog'
import { Button, ErrorNotice, Skeleton } from '../components/ui'
import { useWorkspace } from '../components/workspace'
import { cn } from '../lib/cn'
import { modelSummary, useModelSettings } from '../lib/modelSettings'
import { toast } from 'sonner'

/** Seconds since `active` became true; for the progress indicator. */
function useElapsed(active: boolean): number {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    if (!active) return
    const started = Date.now()
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 500)
    return () => {
      window.clearInterval(timer)
      setSeconds(0)
    }
  }, [active])
  return seconds
}

function Question({ text, muted = false }: { text: string; muted?: boolean }) {
  return (
    <div className="flex justify-end">
      <p
        data-testid="question"
        className={cn(
          'max-w-[85%] rounded-lg rounded-br-sm px-4 py-2.5 text-sm whitespace-pre-wrap',
          muted ? 'bg-slate-200 text-slate-600' : 'bg-accent-600 text-on-accent',
        )}
      >
        {text}
      </p>
    </div>
  )
}

interface Pending {
  question: string
  stage: AskStage
  claims: StreamClaim[]
}

/** The answer while it is made: the stage, then each verified point as the model finishes it. */
function Thinking({ pending, onOpenCitation }: { pending: Pending; onOpenCitation: (citation: Citation) => void }) {
  const seconds = useElapsed(true)
  const settings = useModelSettings()
  const citations = [...new Map(pending.claims.flatMap((c) => c.citations).map((c) => [c.number, c])).values()]
  const label =
    pending.stage === 'searching'
      ? 'Searching your documents…'
      : settings.kind !== 'none'
        ? seconds < 25 || pending.claims.length > 0
          ? `Your model is writing the answer (${modelSummary(settings)})…`
          : 'Still waiting for your model: it may be loading. If it fails, matching passages are shown instead.'
        : seconds < 25 || pending.claims.length > 0
          ? 'Writing an answer from the passages found…'
          : 'Still working: the model may be starting up. If it is unavailable, matching passages are shown instead.'
  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-white px-4 py-3 shadow-sm" data-testid="answer-in-progress">
      {pending.claims.length > 0 && (
        <ClaimList claims={pending.claims} citations={citations} activeCitation={null} onOpenCitation={onOpenCitation} />
      )}
      <div role="status" aria-live="polite" className="flex items-center gap-2.5 text-sm text-slate-600">
        <Loader2 className="size-4 animate-spin text-accent-600" aria-hidden />
        <span>{label}</span>
        <span className="ml-auto tabular-nums text-xs text-slate-400">{seconds} s</span>
      </div>
    </div>
  )
}

function EmptyThread({ workspaceId, hasIndexed }: { workspaceId: string; hasIndexed: boolean | null }) {
  return (
    <div className="mx-auto flex max-w-md flex-col items-center px-6 pt-16 text-center">
      <div className="mb-3 flex size-11 items-center justify-center rounded-full bg-accent-50 text-accent-600">
        <MessageCircleQuestion className="size-5" aria-hidden />
      </div>
      <h1 className="font-semibold text-slate-900">Ask your documents</h1>
      <p className="mt-1 text-sm text-slate-600">
        Answers cite the passages they come from. Click a number like{' '}
        <span className="rounded bg-accent-50 px-1 text-xs font-semibold text-accent-700 ring-1 ring-accent-200">1</span>{' '}
        to see the source. If your documents do not cover a question, you will be told so.
      </p>
      {hasIndexed === false && (
        <p className="mt-4 flex items-center gap-2 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">
          <FileText className="size-4 shrink-0" aria-hidden />
          <span>
            No indexed documents yet.{' '}
            <Link to={`/w/${workspaceId}/sources`} className="font-medium underline">
              Add some first
            </Link>
            .
          </span>
        </p>
      )}
    </div>
  )
}

interface Opened {
  messageId: string
  citation: Citation
}

function ChatThread({ workspaceId, conversationId }: { workspaceId: string; conversationId: string | undefined }) {
  const conversation = useConversation(workspaceId, conversationId)
  const documents = useDocuments(workspaceId)
  const ask = useAsk(workspaceId)
  const navigate = useNavigate()
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState<Pending | null>(null)
  const [failed, setFailed] = useState<{ question: string; message: string; limited: boolean } | null>(null)
  const [opened, setOpened] = useState<Opened | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  const messages = conversation.data?.messages ?? []
  const hasIndexed = documents.data ? documents.data.some((d) => d.status === 'indexed') : null

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [messages.length, pending?.claims.length, pending?.stage, failed])

  const send = (question: string) => {
    setPending({ question, stage: 'searching', claims: [] })
    setFailed(null)
    setDraft('')
    ask.mutate(
      {
        conversationId,
        question,
        onStage: (stage) => setPending((p) => (p ? { ...p, stage } : p)),
        onClaim: (claim) => setPending((p) => (p ? { ...p, claims: [...p.claims, claim] } : p)),
        onModelError: (error) =>
          toast.warning('Your model could not answer', {
            description: `${error.message} Showing quoted passages instead.`,
          }),
      },
      {
        onSuccess: (result) => {
          setPending(null)
          if (!conversationId) navigate(`/w/${workspaceId}/chat/${result.conversationId}`, { replace: true })
        },
        onError: (error) => {
          setPending(null)
          // 429: the hourly question limit; trying again at once would only fail again.
          setFailed({ question, message: error.message, limited: error instanceof ApiError && error.status === 429 })
        },
      },
    )
  }

  const closePanel = useCallback(() => setOpened(null), [])

  if (conversationId && conversation.isError) {
    const missing = conversation.error instanceof ApiError && conversation.error.status === 404
    return (
      <div className="mx-auto max-w-lg p-8">
        <ErrorNotice
          message={missing ? 'This conversation does not exist or was deleted.' : conversation.error.message}
          onRetry={missing ? undefined : () => void conversation.refetch()}
        />
      </div>
    )
  }

  return (
    <div className="h-full min-h-0">
      <div className={cn('flex h-full min-h-0 flex-col', opened && 'xl:pr-[440px]')}>
        <div className="flex-1 overflow-y-auto">
          {conversationId && conversation.isPending ? (
            <div className="mx-auto max-w-3xl space-y-4 px-6 py-8">
              <Skeleton className="ml-auto h-10 w-1/2" />
              <Skeleton className="h-28 w-full" />
            </div>
          ) : messages.length === 0 && !pending && !failed ? (
            <EmptyThread workspaceId={workspaceId} hasIndexed={hasIndexed} />
          ) : (
            <div className="mx-auto max-w-3xl space-y-4 px-6 py-8" data-testid="thread">
              {messages.map((message) =>
                message.role === 'user' ? (
                  <Question key={message.id} text={message.content} />
                ) : (
                  <AnswerView
                    key={message.id}
                    workspaceId={workspaceId}
                    conversationId={conversationId ?? ''}
                    message={message}
                    activeCitation={opened?.messageId === message.id ? opened.citation.number : null}
                    onOpenCitation={(citation) => setOpened({ messageId: message.id, citation })}
                  />
                ),
              )}
              {pending && (
                <>
                  <Question text={pending.question} />
                  <Thinking
                    pending={pending}
                    onOpenCitation={(citation) => setOpened({ messageId: 'pending', citation })}
                  />
                </>
              )}
              {failed && (
                <>
                  <Question text={failed.question} muted />
                  {failed.limited ? (
                    <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
                      {failed.message}
                    </div>
                  ) : (
                    <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
                      <span>The question could not be answered: {failed.message}</span>
                      <Button size="sm" icon={<RotateCcw className="size-3.5" />} onClick={() => send(failed.question)}>
                        Try again
                      </Button>
                    </div>
                  )}
                </>
              )}
              <div ref={bottom} />
            </div>
          )}
        </div>
        <div className="border-t border-slate-200 bg-slate-50 px-6 py-4">
          <div className="mx-auto max-w-3xl">
            <Composer value={draft} onChange={setDraft} onSend={() => send(draft.trim())} busy={pending !== null} />
          </div>
        </div>
      </div>
      {opened && (
        <div className="fixed inset-y-0 right-0 z-30 w-full shadow-2xl sm:w-[440px]">
          <EvidencePanel workspaceId={workspaceId} citation={opened.citation} onClose={closePanel} />
        </div>
      )}
    </div>
  )
}

/** Below 1024 px the history list opens as a drawer from a "History" button. */
function HistoryDrawer({ workspaceId, currentId }: { workspaceId: string; currentId: string | undefined }) {
  const [open, setOpen] = useState(false)
  const navigate = useNavigate()
  // Opening a conversation closes the drawer.
  const [shownFor, setShownFor] = useState(currentId)
  if (shownFor !== currentId) {
    setShownFor(currentId)
    setOpen(false)
  }

  return (
    <RadixDialog.Root open={open} onOpenChange={setOpen}>
      <RadixDialog.Trigger asChild>
        <Button size="sm" icon={<History className="size-4" />}>
          History
        </Button>
      </RadixDialog.Trigger>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-40 bg-black/50 lg:hidden" />
        <RadixDialog.Content className="fixed inset-y-0 left-0 z-50 flex w-72 max-w-[85vw] flex-col bg-white shadow-2xl focus:outline-none lg:hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <RadixDialog.Title className="text-sm font-semibold text-slate-900">Your conversations</RadixDialog.Title>
            <RadixDialog.Description className="sr-only">Open a past conversation or start a new one</RadixDialog.Description>
            <RadixDialog.Close className="rounded p-1 text-slate-500 hover:bg-slate-100" aria-label="Close history">
              <X className="size-4" />
            </RadixDialog.Close>
          </div>
          <div className="min-h-0 flex-1">
            <ConversationList
              workspaceId={workspaceId}
              currentId={currentId}
              onNew={() => {
                setOpen(false)
                navigate(`/w/${workspaceId}/chat`)
              }}
            />
          </div>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  )
}

export function ChatPage() {
  const { workspace, isOwner } = useWorkspace()
  const { conversationId } = useParams()
  const navigate = useNavigate()

  return (
    <div className="flex h-full min-h-0">
      <div className="hidden w-64 shrink-0 border-r border-slate-200 bg-white lg:block">
        <ConversationList
          workspaceId={workspace.id}
          currentId={conversationId}
          onNew={() => navigate(`/w/${workspace.id}/chat`)}
        />
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2 border-b border-slate-200 bg-white px-4 py-2">
          <div className="lg:hidden">
            <HistoryDrawer workspaceId={workspace.id} currentId={conversationId} />
          </div>
          <span className="hidden text-xs text-slate-500 sm:inline lg:ml-2">Answers from</span>
          <ModelBadge workspace={workspace} isOwner={isOwner} />
        </div>
        <div className="min-h-0 flex-1">
          <ChatThread key={conversationId ?? 'new'} workspaceId={workspace.id} conversationId={conversationId} />
        </div>
      </div>
    </div>
  )
}
