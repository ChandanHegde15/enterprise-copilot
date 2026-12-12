import { MessageSquarePlus, Search, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { NavLink, useNavigate } from 'react-router'
import { toast } from 'sonner'

import type { Conversation } from '../../api/client'
import { useConversations, useDeleteConversation } from '../../api/hooks'
import { cn } from '../../lib/cn'
import { formatRelative, historyGroup } from '../../lib/format'
import { Button, ConfirmDialog, ErrorNotice, Skeleton } from '../ui'

/** The current user's past conversations in this workspace (private to them). */
export function ConversationList({
  workspaceId,
  currentId,
  onNew,
}: {
  workspaceId: string
  currentId: string | undefined
  onNew: () => void
}) {
  const conversations = useConversations(workspaceId)
  const remove = useDeleteConversation(workspaceId)
  const navigate = useNavigate()
  const [deleting, setDeleting] = useState<Conversation | null>(null)
  const [filter, setFilter] = useState('')
  const needle = filter.trim().toLowerCase()
  const shown = (conversations.data ?? []).filter((c) => !needle || c.title.toLowerCase().includes(needle))
  // Grouped by when they were last active; the list is already most recent first.
  const groups: { label: string; items: Conversation[] }[] = []
  for (const conversation of shown) {
    const label = historyGroup(conversation.updated_at)
    const last = groups[groups.length - 1]
    if (last?.label === label) last.items.push(conversation)
    else groups.push({ label, items: [conversation] })
  }

  const onDelete = () => {
    if (!deleting) return
    const target = deleting
    remove.mutate(target.id, {
      onSuccess: () => {
        setDeleting(null)
        toast.success('Conversation deleted')
        if (target.id === currentId) navigate(`/w/${workspaceId}/chat`, { replace: true })
      },
      onError: (error) => {
        setDeleting(null)
        toast.error(error.message)
      },
    })
  }

  return (
    <nav aria-label="Conversations" className="flex h-full flex-col">
      <div className="p-3">
        <Button className="w-full" icon={<MessageSquarePlus className="size-4" />} onClick={onNew}>
          New conversation
        </Button>
        {(conversations.data?.length ?? 0) > 0 && (
          <label className="relative mt-2 block">
            <span className="sr-only">Search your conversations</span>
            <Search className="pointer-events-none absolute top-2 left-2.5 size-3.5 text-slate-400" aria-hidden />
            <input
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Search history"
              className="h-8 w-full rounded-md border border-slate-200 bg-white pr-2 pl-8 text-sm text-slate-900 placeholder:text-slate-400"
            />
          </label>
        )}
      </div>
      <div className="flex-1 overflow-y-auto px-2 pb-3">
        {conversations.isPending ? (
          <div className="space-y-2 px-1">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : conversations.isError ? (
          <ErrorNotice message={conversations.error.message} onRetry={() => void conversations.refetch()} />
        ) : conversations.data.length === 0 ? (
          <p className="px-2 py-4 text-center text-xs text-slate-500">
            Your questions will appear here. Only you can see your conversations.
          </p>
        ) : shown.length === 0 ? (
          <p className="px-2 py-4 text-center text-xs text-slate-500">No conversation matches “{filter.trim()}”.</p>
        ) : (
          groups.map((group) => (
          <section key={group.label} aria-label={group.label} className="mb-2">
          <h3 className="px-2.5 pt-2 pb-1 text-[11px] font-semibold tracking-wide text-slate-400 uppercase">{group.label}</h3>
          <ul className="space-y-0.5">
            {group.items.map((conversation) => (
              <li key={conversation.id} className="group relative">
                <NavLink
                  to={`/w/${workspaceId}/chat/${conversation.id}`}
                  className={({ isActive }) =>
                    cn(
                      'block rounded-md py-2 pr-8 pl-2.5 text-sm',
                      isActive ? 'bg-accent-50 text-accent-800' : 'text-slate-700 hover:bg-slate-100',
                    )
                  }
                >
                  <span className="block truncate font-medium">{conversation.title}</span>
                  <span className="block text-xs text-slate-500">
                    {formatRelative(conversation.updated_at)}
                  </span>
                </NavLink>
                <button
                  type="button"
                  onClick={() => setDeleting(conversation)}
                  aria-label={`Delete conversation ${conversation.title}`}
                  className="absolute top-2 right-1.5 rounded p-1 text-slate-400 opacity-0 group-hover:opacity-100 hover:bg-slate-200 hover:text-slate-700 focus:opacity-100"
                >
                  <Trash2 className="size-3.5" />
                </button>
              </li>
            ))}
          </ul>
          </section>
          ))
        )}
      </div>
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title="Delete this conversation?"
        description="Its questions, answers and feedback are removed. Your documents are not affected."
        confirmLabel="Delete"
        onConfirm={onDelete}
        pending={remove.isPending}
      />
    </nav>
  )
}
