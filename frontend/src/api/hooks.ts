/** Server data through TanStack Query: one place for keys, polling and cache updates. */
import { QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { setSignedOutOnPurpose } from '../auth/next'
import {
  api,
  type DocumentInfo,
  type Member,
  type Providers,
  type Source,
  type SourceCreate,
  type SourceUpdate,
  type User,
  type Workspace,
} from './client'

/** How often to re-check documents and sources while something is still in progress. */
export const POLL_MS = 1500

export const keys = {
  me: ['me'] as const,
  providers: ['providers'] as const,
  workspaces: ['workspaces'] as const,
  members: (ws: string) => ['workspaces', ws, 'members'] as const,
  documents: (ws: string) => ['workspaces', ws, 'documents'] as const,
  sources: (ws: string) => ['workspaces', ws, 'sources'] as const,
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
    onMutate: () => setSignedOutOnPurpose(true),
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
    mutationFn: (name: string) =>
      api<Workspace>('/workspaces', { method: 'POST', body: { name } }),
    onSuccess: (created) => {
      client.setQueryData<Workspace[]>(keys.workspaces, (old) => [...(old ?? []), created])
      void client.invalidateQueries({ queryKey: keys.workspaces, exact: true })
    },
  })
}

export function useMembers(workspaceId: string) {
  return useQuery({
    queryKey: keys.members(workspaceId),
    queryFn: ({ signal }) => api<Member[]>(`/workspaces/${workspaceId}/members`, { signal }),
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
      if (changed) void client.invalidateQueries({ queryKey: keys.documents(workspaceId) })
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
    },
  })
}
