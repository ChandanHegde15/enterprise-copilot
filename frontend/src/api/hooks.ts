/** Server data through TanStack Query: one place for keys, polling and cache updates. */
import { QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { setSignedOutOnPurpose } from '../auth/next'
import {
  api,
  askStream,
  type AskResponse,
  type Conversation,
  type ConversationDetail,
  type DocumentInfo,
  type Feedback,
  type Invite,
  type InviteCreate,
  type InviteCreated,
  type InvitePreview,
  type JoinResult,
  type Passage,
  type Member,
  type Providers,
  type Source,
  type SourceCreate,
  type SourceUpdate,
  type Usage,
  type User,
  type Workspace,
  type WorkspaceUpdate,
  type WorkspaceCreate,
  type ProfileUpdate,
  type MemberAdd,
  type MemberRole,
} from './client'
import { askWithBrowserModel, type BrowserAskHandlers } from '../lib/askWithBrowserModel'
import { forgetApiKey, getModelSettings } from '../lib/modelSettings'

/** How often to re-check documents and sources while something is still in progress. */
export const POLL_MS = 1500

export const keys = {
  me: ['me'] as const,
  providers: ['providers'] as const,
  workspaces: ['workspaces'] as const,
  usage: ['usage'] as const,
  members: (ws: string) => ['workspaces', ws, 'members'] as const,
  invites: (ws: string) => ['workspaces', ws, 'invites'] as const,
  documents: (ws: string) => ['workspaces', ws, 'documents'] as const,
  sources: (ws: string) => ['workspaces', ws, 'sources'] as const,
  conversations: (ws: string) => ['workspaces', ws, 'conversations'] as const,
  conversation: (ws: string, id: string) => ['workspaces', ws, 'conversations', id] as const,
  passage: (ws: string, doc: string, chunk: string) =>
    ['workspaces', ws, 'passages', doc, chunk] as const,
}

// ----------------------------------------------------------------------------------- usage

/** The signed-in user's fair-use quotas and hourly limits (the usage bar). */
export function useUsage() {
  return useQuery({
    queryKey: keys.usage,
    queryFn: ({ signal }) => api<Usage>('/usage', { signal }),
  })
}

/** After anything that may change the numbers (also after a refusal: it may have counted). */
export function refreshUsage(client: QueryClient): void {
  void client.invalidateQueries({ queryKey: keys.usage })
}

// ------------------------------------------------------------------------------------ auth

/** The signed-in user; `null` once we know nobody is signed in. */
export function useMe() {
  return useQuery<User | null>({
    queryKey: keys.me,
    // 401 here just means "not signed in": no redirect loop, no retries.
    queryFn: ({ signal }) => api<User>('/auth/me', { signal, quiet401: true }),
    retry: false,
    staleTime: Infinity,
  })
}

export function useProviders() {
  return useQuery({
    queryKey: keys.providers,
    queryFn: ({ signal }) => api<Providers>('/auth/providers', { signal }),
    staleTime: Infinity,
  })
}

/**
 * Switch the signed-in user (or sign out with `null`): everything cached for the previous user
 * is dropped, while the `me` query that the route guard observes stays and is updated.
 */
export function setSignedInUser(client: QueryClient, user: User | null): void {
  if (user) setSignedOutOnPurpose(false)
  client.setQueryData(keys.me, user)
  client.removeQueries({ predicate: (query) => query.queryKey[0] !== keys.me[0] })
}

/** The person's own name and organization (separate from any workspace's name). */
export function useUpdateProfile() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: ProfileUpdate) => api<User>('/auth/me', { method: 'PATCH', body }),
    onSuccess: (user) => {
      client.setQueryData(keys.me, user)
      // Member lists show names and organizations.
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] === 'workspaces' && q.queryKey[2] === 'members' })
    },
  })
}

export function useDevLogin() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { email: string; name?: string }) =>
      api<User>('/auth/dev-login', { method: 'POST', body }),
    onSuccess: (user) => setSignedInUser(client, user),
  })
}

export function useLogout() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<void>('/auth/logout', { method: 'POST' }),
    onMutate: () => {
      setSignedOutOnPurpose(true)
      // An API key not explicitly remembered on this device goes with the session.
      if (!getModelSettings().rememberKey) forgetApiKey()
    },
    onSettled: () => setSignedInUser(client, null),
  })
}

// ------------------------------------------------------------------------------ workspaces

export function useWorkspaces() {
  return useQuery({
    queryKey: keys.workspaces,
    queryFn: ({ signal }) => api<Workspace[]>('/workspaces', { signal }),
  })
}

export function useCreateWorkspace() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: WorkspaceCreate) => api<Workspace>('/workspaces', { method: 'POST', body }),
    onSuccess: (created) => {
      client.setQueryData<Workspace[]>(keys.workspaces, (old) => [...(old ?? []), created])
      void client.invalidateQueries({ queryKey: keys.workspaces, exact: true })
    },
    onSettled: () => refreshUsage(client),
  })
}

/** Owner settings: rename, or allow members' own cloud models. */
export function useUpdateWorkspace(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: WorkspaceUpdate) =>
      api<Workspace>(`/workspaces/${workspaceId}`, { method: 'PATCH', body }),
    onSuccess: (updated) => {
      client.setQueryData<Workspace[]>(keys.workspaces, (old) =>
        (old ?? []).map((w) => (w.id === updated.id ? updated : w)),
      )
      void client.invalidateQueries({ queryKey: keys.workspaces, exact: true })
    },
  })
}

/** Delete the workspace for everyone (owner). */
export function useDeleteWorkspace(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api<void>(`/workspaces/${workspaceId}`, { method: 'DELETE' }),
    onSuccess: () => forgetWorkspace(client, workspaceId),
    onSettled: () => refreshUsage(client),
  })
}

function forgetWorkspace(client: QueryClient, workspaceId: string) {
  client.setQueryData<Workspace[]>(keys.workspaces, (old) => old?.filter((w) => w.id !== workspaceId))
  client.removeQueries({ predicate: (q) => q.queryKey[0] === 'workspaces' && q.queryKey[1] === workspaceId })
  void client.invalidateQueries({ queryKey: keys.workspaces, exact: true })
}

/** The owner removes a member, or a member leaves (their own id). */
export function useRemoveMember(workspaceId: string, myId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (userId: string) =>
      api<void>(`/workspaces/${workspaceId}/members/${userId}`, { method: 'DELETE' }),
    onSuccess: (_, userId) => {
      if (userId === myId) forgetWorkspace(client, workspaceId)
      else client.setQueryData<Member[]>(keys.members(workspaceId), (old) => old?.filter((m) => m.user_id !== userId))
    },
  })
}

export function useChangeRole(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: MemberRole }) =>
      api<Member>(`/workspaces/${workspaceId}/members/${userId}`, { method: 'PATCH', body: { role } }),
    onSuccess: (member) =>
      client.setQueryData<Member[]>(keys.members(workspaceId), (old) =>
        old?.map((m) => (m.user_id === member.user_id ? member : m)),
      ),
  })
}

/** Hand the workspace over: the new owner gets every right, you stay on as an admin. */
export function useTransferOwnership(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (userId: string) =>
      api<Member[]>(`/workspaces/${workspaceId}/transfer`, { method: 'POST', body: { user_id: userId } }),
    onSuccess: (members) => {
      client.setQueryData(keys.members(workspaceId), members)
      // Your own role in this workspace changed.
      void client.invalidateQueries({ queryKey: keys.workspaces })
    },
  })
}

// --------------------------------------------------------------------------- invitations

export function useInvites(workspaceId: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.invites(workspaceId),
    queryFn: ({ signal }) => api<Invite[]>(`/workspaces/${workspaceId}/invites`, { signal }),
    enabled,
  })
}

export function useCreateInvite(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: InviteCreate) =>
      api<InviteCreated>(`/workspaces/${workspaceId}/invites`, { method: 'POST', body }),
    onSuccess: () => void client.invalidateQueries({ queryKey: keys.invites(workspaceId) }),
  })
}

export function useDeleteInvite(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      api<void>(`/workspaces/${workspaceId}/invites/${id}`, { method: 'DELETE' }),
    onSuccess: (_, id) => {
      client.setQueryData<Invite[]>(keys.invites(workspaceId), (old) => old?.filter((i) => i.id !== id))
    },
  })
}

/** What an invitation link is for (the token travels in the body, never in a URL). */
export function useInvitePreview(token: string | null) {
  return useQuery({
    queryKey: ['invite-preview', token],
    queryFn: ({ signal }) => api<InvitePreview>('/invites/preview', { method: 'POST', body: { token }, signal }),
    enabled: Boolean(token),
    retry: false,
  })
}

export function useAcceptInvite() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (token: string) => api<JoinResult>('/invites/accept', { method: 'POST', body: { token } }),
    onSuccess: () => void client.invalidateQueries({ queryKey: keys.workspaces, exact: true }),
  })
}

export function useMembers(workspaceId: string) {
  return useQuery({
    queryKey: keys.members(workspaceId),
    queryFn: ({ signal }) => api<Member[]>(`/workspaces/${workspaceId}/members`, { signal }),
  })
}

export function useAddMember(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: MemberAdd) => api<Member>(`/workspaces/${workspaceId}/members`, { method: 'POST', body }),
    onSuccess: (member) => {
      client.setQueryData<Member[]>(keys.members(workspaceId), (old) => [...(old ?? []), member])
    },
  })
}

// ------------------------------------------------------------------------------- documents

const docInProgress = (d: DocumentInfo) => d.status === 'processing' || d.status === 'ready'

export function useDocuments(workspaceId: string) {
  return useQuery({
    queryKey: keys.documents(workspaceId),
    queryFn: ({ signal }) =>
      api<DocumentInfo[]>(`/workspaces/${workspaceId}/documents`, {
        signal,
        query: { limit: 500 },
      }),
    // Live status: keep polling while any document is still being indexed.
    refetchInterval: (query) => (query.state.data?.some(docInProgress) ? POLL_MS : false),
  })
}

export function useReindexDocument(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (documentId: string) =>
      api<DocumentInfo>(`/workspaces/${workspaceId}/documents/${documentId}/reindex`, {
        method: 'POST',
      }),
    onSuccess: (updated) => {
      client.setQueryData<DocumentInfo[]>(keys.documents(workspaceId), (old) =>
        old?.map((d) => (d.id === updated.id ? updated : d)),
      )
    },
  })
}

export function useDeleteDocument(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (documentId: string) =>
      api<void>(`/workspaces/${workspaceId}/documents/${documentId}`, { method: 'DELETE' }),
    onSuccess: (_, documentId) => {
      client.setQueryData<DocumentInfo[]>(keys.documents(workspaceId), (old) =>
        old?.filter((d) => d.id !== documentId),
      )
      refreshUsage(client)
    },
  })
}

// --------------------------------------------------------------------------------- sources

export function useSources(workspaceId: string) {
  const client = useQueryClient()
  return useQuery({
    queryKey: keys.sources(workspaceId),
    queryFn: async ({ signal }) => {
      const sources = await api<Source[]>(`/workspaces/${workspaceId}/sources`, { signal })
      // A sync changes the document list too: refresh it while a sync runs and when it ends.
      const previous = client.getQueryData<Source[]>(keys.sources(workspaceId))
      const changed = sources.some((s) => {
        const before = previous?.find((p) => p.id === s.id)
        return s.status === 'syncing' || (before !== undefined && before.status !== s.status)
      })
      if (changed) {
        void client.invalidateQueries({ queryKey: keys.documents(workspaceId) })
        refreshUsage(client)
      }
      return sources
    },
    refetchInterval: (query) =>
      query.state.data?.some((s) => s.status === 'syncing') ? POLL_MS : false,
  })
}

function replaceSource(old: Source[] | undefined, updated: Source): Source[] | undefined {
  return old?.map((s) => (s.id === updated.id ? updated : s))
}

export function useCreateSource(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: SourceCreate) =>
      api<Source>(`/workspaces/${workspaceId}/sources`, { method: 'POST', body }),
    onSuccess: (created) => {
      client.setQueryData<Source[]>(keys.sources(workspaceId), (old) => [created, ...(old ?? [])])
    },
    onSettled: () => refreshUsage(client),
  })
}

export function useUpdateSource(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: SourceUpdate }) =>
      api<Source>(`/workspaces/${workspaceId}/sources/${id}`, { method: 'PATCH', body }),
    onSuccess: (updated) => {
      client.setQueryData<Source[]>(keys.sources(workspaceId), (old) => replaceSource(old, updated))
    },
  })
}

export function useSyncSource(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      api<Source>(`/workspaces/${workspaceId}/sources/${id}/sync`, { method: 'POST' }),
    onSuccess: (updated) => {
      client.setQueryData<Source[]>(keys.sources(workspaceId), (old) => replaceSource(old, updated))
    },
  })
}

export function useDeleteSource(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      api<void>(`/workspaces/${workspaceId}/sources/${id}`, { method: 'DELETE' }),
    onSuccess: (_, id) => {
      client.setQueryData<Source[]>(keys.sources(workspaceId), (old) =>
        old?.filter((s) => s.id !== id),
      )
      void client.invalidateQueries({ queryKey: keys.documents(workspaceId) })
      refreshUsage(client)
    },
  })
}

// --------------------------------------------------------------------------- conversations

export function useConversations(workspaceId: string) {
  return useQuery({
    queryKey: keys.conversations(workspaceId),
    queryFn: ({ signal }) =>
      api<Conversation[]>(`/workspaces/${workspaceId}/conversations`, { signal }),
  })
}

export function useConversation(workspaceId: string, conversationId: string | undefined) {
  return useQuery({
    queryKey: keys.conversation(workspaceId, conversationId ?? 'none'),
    queryFn: ({ signal }) =>
      api<ConversationDetail>(`/workspaces/${workspaceId}/conversations/${conversationId}`, {
        signal,
      }),
    enabled: conversationId !== undefined,
  })
}

export function useDeleteConversation(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      api<void>(`/workspaces/${workspaceId}/conversations/${id}`, { method: 'DELETE' }),
    onSuccess: (_, id) => {
      client.setQueryData<Conversation[]>(keys.conversations(workspaceId), (old) =>
        old?.filter((c) => c.id !== id),
      )
      client.removeQueries({ queryKey: keys.conversation(workspaceId, id) })
    },
  })
}

/**
 * Ask a question. Without a conversation, one is created first (its title comes from the
 * question). On success the conversation's cache gets the question and the answer.
 */
export function useAsk(workspaceId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({
      conversationId,
      question,
      onStage,
      onClaim,
      onModelError,
    }: {
      conversationId: string | undefined
      question: string
    } & BrowserAskHandlers): Promise<AskResponse & { conversationId: string }> => {
      const id =
        conversationId ??
        (await api<Conversation>(`/workspaces/${workspaceId}/conversations`, {
          method: 'POST',
          body: {},
        })).id
      const settings = getModelSettings()
      if (settings.kind !== 'none') {
        // The visitor's own model, called by this browser; the server still searches and checks.
        const result = await askWithBrowserModel(workspaceId, id, question, settings, {
          onStage,
          onClaim,
          onModelError,
        })
        return { ...result, conversationId: id }
      }
      // Streamed: stages and verified claims show while the answer is written.
      const result = await askStream(
        `/workspaces/${workspaceId}/conversations/${id}/messages/stream`,
        question,
        { onStage, onClaim },
      )
      return { ...result, conversationId: id }
    },
    onSuccess: ({ conversationId, question, answer }) => {
      const key = keys.conversation(workspaceId, conversationId)
      const cached = client.getQueryData<ConversationDetail>(key)
      // Show the new messages at once (also for a conversation created just now); the
      // refetch below then brings the server's version (title, order).
      client.setQueryData<ConversationDetail>(key, {
        id: conversationId,
        title: cached?.title ?? question.content.slice(0, 80),
        created_at: cached?.created_at ?? question.created_at,
        updated_at: answer.created_at,
        messages: [...(cached?.messages ?? []), question, answer],
      })
      // New title and order in the history list.
      void client.invalidateQueries({ queryKey: keys.conversations(workspaceId), exact: true })
      void client.invalidateQueries({ queryKey: key })
    },
    onSettled: () => refreshUsage(client),
  })
}

export function useFeedback(workspaceId: string, conversationId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({
      messageId,
      rating,
      comment,
    }: {
      messageId: string
      rating: 1 | -1
      comment?: string | null
    }) =>
      api<Feedback>(`/workspaces/${workspaceId}/messages/${messageId}/feedback`, {
        method: 'POST',
        body: { rating, comment: comment ?? null },
      }),
    onSuccess: (feedback) => {
      client.setQueryData<ConversationDetail>(
        keys.conversation(workspaceId, conversationId),
        (old) =>
          old && {
            ...old,
            messages: old.messages.map((m) =>
              m.id === feedback.message_id ? { ...m, feedback: feedback.rating } : m,
            ),
          },
      )
    },
  })
}

/** A cited passage with its neighbours, for the evidence panel. */
export function usePassage(
  workspaceId: string,
  documentId: string | null | undefined,
  chunkId: string | null | undefined,
) {
  return useQuery({
    queryKey: keys.passage(workspaceId, documentId ?? '-', chunkId ?? '-'),
    queryFn: ({ signal }) =>
      api<Passage>(`/workspaces/${workspaceId}/documents/${documentId}/chunks/${chunkId}`, {
        signal,
        query: { context: 1 },
      }),
    enabled: Boolean(documentId && chunkId),
    staleTime: 5 * 60_000,
  })
}
