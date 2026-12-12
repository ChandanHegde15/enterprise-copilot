/**
 * The only way the app talks to the backend.
 *
 * - Same origin: `/api` is proxied (Vite locally, a Vercel rewrite in production), so the
 *   httpOnly session cookie travels automatically and stays first-party.
 * - Errors are RFC 9457 problem+json; they become an `ApiError` whose `message` is the server's
 *   `detail`, ready to show to the user.
 * - A 401 tells the app to go to the login page (see `onUnauthorized`).
 */
import type { components } from './schema'

export type Schemas = components['schemas']
export type User = Schemas['UserOut']
export type Providers = Schemas['ProvidersOut']
export type Workspace = Schemas['WorkspaceOut']
export type Member = Schemas['MemberOut']
export type DocumentInfo = Schemas['DocumentOut']
export type DocumentStatus = Schemas['DocumentStatus']
export type Passage = Schemas['PassageOut']
export type Source = Schemas['SourceOut']
export type SourceCreate = Schemas['SourceCreate']
export type SourceUpdate = Schemas['SourceUpdate']
export type Conversation = Schemas['ConversationOut']
export type ConversationDetail = Schemas['ConversationDetail']
export type Message = Schemas['MessageOut']
export type Citation = Schemas['CitationOut']
export type Claim = Schemas['ClaimOut']
export type AnswerStatus = Schemas['AnswerStatus']
export type AskResponse = Schemas['AskResponse']
export type Feedback = Schemas['FeedbackOut']
export type Usage = Schemas['UsageOut']
export type WorkspaceUpdate = Schemas['WorkspaceUpdate']
export type WorkspaceCreate = Schemas['WorkspaceCreate']
export type ProfileUpdate = Schemas['ProfileUpdate']
export type MemberAdd = Schemas['MemberAdd']
export type MemberRole = Schemas['MemberRoleUpdate']['role']
export type PrepareResponse = Schemas['PrepareResponse']
export type CompleteIn = Schemas['CompleteIn']
export type Invite = Schemas['InviteOut']
export type InviteCreated = Schemas['InviteCreated']
export type InviteCreate = Schemas['InviteCreate']
export type InvitePreview = Schemas['InvitePreview']
export type JoinResult = Schemas['JoinResult']

/** What a sync stores in `source.last_sync` (see backend `app/connectors/sync.py`). */
export interface SyncSummary {
  commit_sha: string
  counts: { added: number; changed: number; removed: number; unchanged: number; skipped: number }
  added: string[]
  changed: string[]
  removed: string[]
  skipped: { path: string; reason: string }[]
}

export interface Problem {
  type?: string
  title?: string
  status?: number
  detail?: string
  errors?: { loc: (string | number)[]; msg: string; type: string }[]
  [key: string]: unknown
}

export class ApiError extends Error {
  readonly status: number
  readonly problem: Problem

  constructor(status: number, problem: Problem) {
    super(describeProblem(status, problem))
    this.name = 'ApiError'
    this.status = status
    this.problem = problem
  }
}

/** A readable sentence for the user, preferring the server's own words. */
export function describeProblem(status: number, problem: Problem): string {
  if (problem.errors?.length) {
    // FastAPI validation: name the field and the reason ("repository: Value error, ...").
    return problem.errors
      .map((e) => {
        const field = e.loc.filter((part) => part !== 'body').join('.')
        const msg = e.msg.replace(/^Value error, /, '')
        return field ? `${field}: ${msg}` : msg
      })
      .join('; ')
  }
  if (problem.detail) return problem.detail
  // Fair-use limits normally explain themselves in `detail`; these cover a bare status
  // (from a proxy, for example).
  if (status === 429) return 'Too many requests for this demo. Wait a few minutes and try again.'
  if (status === 413) return 'Too large for the limits of this demo.'
  if (problem.title) return problem.title
  if (status === 0) return 'Cannot reach the server. Check your connection and try again.'
  return `The request failed (HTTP ${status}).`
}

let unauthorizedHandler: (() => void) | null = null

/** Called (once per 401) so the app can clear its state and show the login page. */
export function onUnauthorized(handler: () => void): void {
  unauthorizedHandler = handler
}

async function toProblem(response: Response): Promise<Problem> {
  const text = await response.text()
  try {
    const parsed: unknown = JSON.parse(text)
    if (parsed && typeof parsed === 'object') return parsed as Problem
  } catch {
    // Not JSON (a proxy error page, for example): fall through.
  }
  return { status: response.status, title: response.statusText }
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  body?: unknown
  query?: Record<string, string | number | undefined>
  signal?: AbortSignal
  /** Set for calls where a 401 is an expected answer (the "who am I" check). */
  quiet401?: boolean
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query, signal, quiet401 = false } = options
  let url = `/api/v1${path}`
  if (query) {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined) params.set(key, String(value))
    }
    const qs = params.toString()
    if (qs) url += `?${qs}`
  }
  let response: Response
  try {
    response = await fetch(url, {
      method,
      signal,
      credentials: 'same-origin',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, {})
  }
  if (!response.ok) {
    const problem = await toProblem(response)
    if (response.status === 401 && !quiet401) unauthorizedHandler?.()
    throw new ApiError(response.status, problem)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

/**
 * Upload one file with progress. `fetch` cannot report upload progress, so this uses XHR.
 * Resolves with the created document; rejects with an `ApiError` (409 duplicate, 413, 415, 422).
 */
export function uploadDocument(
  workspaceId: string,
  file: File,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<DocumentInfo> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `/api/v1/workspaces/${workspaceId}/documents`)
    xhr.withCredentials = true
    xhr.responseType = 'text'
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    xhr.onload = () => {
      let parsed: unknown = null
      try {
        parsed = JSON.parse(xhr.responseText)
      } catch {
        parsed = null
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(parsed as DocumentInfo)
        return
      }
      const problem: Problem =
        parsed && typeof parsed === 'object' ? (parsed as Problem) : { status: xhr.status }
      if (xhr.status === 401) unauthorizedHandler?.()
      reject(new ApiError(xhr.status, problem))
    }
    xhr.onerror = () => reject(new ApiError(0, {}))
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'))
    signal?.addEventListener('abort', () => xhr.abort(), { once: true })
    const form = new FormData()
    form.append('file', file)
    xhr.send(form)
  })
}

/** A verified claim sent while the answer is being written. */
export interface StreamClaim {
  text: string
  sources: number[]
  citations: Citation[]
}

export type AskStage = 'searching' | 'writing'

export interface AskStreamHandlers {
  onStage?: (stage: AskStage) => void
  onClaim?: (claim: StreamClaim) => void
}

/**
 * Ask a question through `POST …/messages/stream` (server-sent events): stages and verified
 * claims arrive while the answer is made; resolves with the stored question and answer.
 * Errors before the stream starts (404, 429) and `error` events become an `ApiError`.
 */
export async function askStream(
  path: string,
  question: string,
  handlers: AskStreamHandlers = {},
  signal?: AbortSignal,
): Promise<AskResponse> {
  let response: Response
  try {
    response = await fetch(`/api/v1${path}`, {
      method: 'POST',
      signal,
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ question }),
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, {})
  }
  if (!response.ok) {
    const problem = await toProblem(response)
    if (response.status === 401) unauthorizedHandler?.()
    throw new ApiError(response.status, problem)
  }
  if (!response.body) throw new ApiError(0, { detail: 'The answer stream could not be read.' })

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  let result: AskResponse | null = null
  const handle = (block: string) => {
    let name = 'message'
    const data: string[] = []
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) name = line.slice(6).trim()
      else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
    }
    if (data.length === 0) return
    const payload: unknown = JSON.parse(data.join('\n'))
    if (name === 'stage') handlers.onStage?.((payload as { stage: AskStage }).stage)
    else if (name === 'claim') handlers.onClaim?.(payload as StreamClaim)
    else if (name === 'done') result = payload as AskResponse
    else if (name === 'error') {
      const problem = payload as Problem
      throw new ApiError(problem.status ?? 500, problem)
    }
  }
  for (;;) {
    const { done, value } = await reader.read()
    if (value) buffer += value.replace(/\r\n/g, '\n')
    let end = buffer.indexOf('\n\n')
    while (end >= 0) {
      handle(buffer.slice(0, end))
      buffer = buffer.slice(end + 2)
      end = buffer.indexOf('\n\n')
    }
    if (done) break
  }
  if (buffer.trim()) handle(buffer)
  if (result === null) throw new ApiError(0, { detail: 'The answer stopped before it was complete. Try again.' })
  return result
}
