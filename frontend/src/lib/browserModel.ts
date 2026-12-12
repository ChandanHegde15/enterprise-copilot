/**
 * Calls the visitor's own model from this browser (Module 11).
 *
 * The prompt comes from the server (`…/messages/prepare`): the server searched the workspace
 * and chose the passages. This module only sends that prompt to an OpenAI-compatible
 * `chat/completions` endpoint (Ollama on this computer, or a cloud provider with the visitor's
 * key) and streams the reply back. The server then checks the reply's citations before
 * anything is stored, so a claim shown here early is only a preview.
 */
import type { Citation } from '../api/client'
import { findQuote } from './quote'
import { listAnthropicModels, streamAnthropic } from './anthropicModel'

export type BrowserModelErrorCode = 'timeout' | 'unreachable' | 'http_error' | 'bad_response' | 'empty_reply' | 'truncated'

export class BrowserModelError extends Error {
  readonly code: BrowserModelErrorCode
  readonly status: number | null

  constructor(code: BrowserModelErrorCode, message: string, status: number | null = null) {
    super(message)
    this.name = 'BrowserModelError'
    this.code = code
    this.status = status
  }
}

export interface ChatMessage {
  role: 'system' | 'user'
  content: string
}

export interface ModelEndpoint {
  baseUrl: string // ends with /v1 (or the provider's equivalent)
  model: string
  apiKey?: string
  /** Ollama: turn Qwen3's thinking off (much faster, same answers). */
  ollama?: boolean
  /** Anthropic's Messages API instead of an OpenAI-compatible endpoint. */
  anthropic?: boolean
}

export const MODEL_TIMEOUT_MS = 180_000

function headers(endpoint: ModelEndpoint): Record<string, string> {
  const result: Record<string, string> = { 'Content-Type': 'application/json' }
  if (endpoint.apiKey) result.Authorization = `Bearer ${endpoint.apiKey}`
  return result
}

/** Explain an HTTP status from a model server in the visitor's terms. */
function httpMessage(status: number): string {
  if (status === 401 || status === 403) return 'The model server refused the API key.'
  if (status === 404) return 'The model server does not know this model name.'
  if (status === 429) return 'The model provider says you are over your rate limit or quota.'
  return `The model server answered with HTTP ${status}.`
}

/**
 * Stream a reply. Calls `onText` with the text so far; resolves with the whole reply.
 * Asks for a JSON object; a server that rejects `response_format` (HTTP 400) is asked again
 * without it (the prompt asks for JSON anyway).
 */
export async function streamChat(
  endpoint: ModelEndpoint,
  messages: ChatMessage[],
  onText: (piece: string) => void,
  signal?: AbortSignal,
): Promise<string> {
  if (endpoint.anthropic) return streamAnthropic(endpoint, messages, onText, signal)
  const timeout = new AbortController()
  const timer = window.setTimeout(() => timeout.abort(), MODEL_TIMEOUT_MS)
  const abort = () => timeout.abort()
  signal?.addEventListener('abort', abort, { once: true })
  try {
    let response = await post(endpoint, messages, true, timeout.signal)
    if (response.status === 400) response = await post(endpoint, messages, false, timeout.signal)
    if (!response.ok) throw new BrowserModelError('http_error', httpMessage(response.status), response.status)
    if (!response.body) throw new BrowserModelError('bad_response', 'The model server sent no reply body.')
    return await readStream(response.body, onText)
  } catch (error) {
    if (error instanceof BrowserModelError) throw error
    if (timeout.signal.aborted) {
      if (signal?.aborted) throw new DOMException('Cancelled', 'AbortError')
      throw new BrowserModelError('timeout', 'The model took too long to answer.')
    }
    throw new BrowserModelError('unreachable', 'The model server could not be reached from this browser.')
  } finally {
    window.clearTimeout(timer)
    signal?.removeEventListener('abort', abort)
  }
}

function post(endpoint: ModelEndpoint, messages: ChatMessage[], json: boolean, signal: AbortSignal): Promise<Response> {
  const body: Record<string, unknown> = {
    model: endpoint.model,
    messages,
    temperature: 0.1,
    max_tokens: 1024,
    stream: true,
  }
  if (json) body.response_format = { type: 'json_object' }
  if (endpoint.ollama) body.reasoning_effort = 'none'
  return fetch(`${endpoint.baseUrl.replace(/\/+$/, '')}/chat/completions`, {
    method: 'POST',
    headers: headers(endpoint),
    body: JSON.stringify(body),
    signal,
    credentials: 'omit', // never send this site's cookies to a model server
    referrerPolicy: 'no-referrer',
  })
}

async function readStream(body: NonNullable<Response["body"]>, onText: (piece: string) => void): Promise<string> {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  let text = ''
  let finish: string | null = null
  const line = (raw: string) => {
    const trimmed = raw.trim()
    if (!trimmed.startsWith('data:')) return false
    const data = trimmed.slice(5).trim()
    if (data === '[DONE]') return true
    let choice: { delta?: { content?: unknown }; finish_reason?: string | null }
    try {
      choice = (JSON.parse(data) as { choices: (typeof choice)[] }).choices[0]
    } catch {
      throw new BrowserModelError('bad_response', 'The model server sent an unexpected reply.')
    }
    finish = choice?.finish_reason ?? finish
    const piece = choice?.delta?.content
    if (typeof piece === 'string' && piece) {
      text += piece
      onText(piece)
    }
    return false
  }
  outer: for (;;) {
    const { done, value } = await reader.read()
    if (value) buffer += value
    let end = buffer.indexOf('\n')
    while (end >= 0) {
      if (line(buffer.slice(0, end))) break outer
      buffer = buffer.slice(end + 1)
      end = buffer.indexOf('\n')
    }
    if (done) {
      if (buffer.trim()) line(buffer)
      break
    }
  }
  if (finish === 'length') throw new BrowserModelError('truncated', 'The reply was cut off (too long).')
  if (!text.replace(/<think>[\s\S]*?<\/think>/gi, '').trim()) {
    throw new BrowserModelError('empty_reply', 'The model sent an empty reply.')
  }
  return text
}

/** Check that the endpoint answers and list its models (`GET …/models`). */
export async function listModels(endpoint: Omit<ModelEndpoint, 'model'>, signal?: AbortSignal): Promise<string[]> {
  if (endpoint.anthropic) return listAnthropicModels(endpoint)
  let response: Response
  try {
    response = await fetch(`${endpoint.baseUrl.replace(/\/+$/, '')}/models`, {
      headers: endpoint.apiKey ? { Authorization: `Bearer ${endpoint.apiKey}` } : undefined,
      signal: signal ?? AbortSignal.timeout(10_000),
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
    })
  } catch {
    throw new BrowserModelError('unreachable', 'The model server could not be reached from this browser.')
  }
  if (!response.ok) throw new BrowserModelError('http_error', httpMessage(response.status), response.status)
  try {
    const data = (await response.json()) as { data?: { id?: unknown }[] }
    return (data.data ?? []).map((m) => m.id).filter((id): id is string => typeof id === 'string')
  } catch {
    throw new BrowserModelError('bad_response', 'The model server sent an unexpected reply.')
  }
}

/**
 * Ask Ollama to load the model into memory now, and keep it there for an hour, so the first
 * real question does not wait for the load (tens of seconds on a small GPU). Uses Ollama's
 * native `/api/generate` with no prompt, which only loads the model. Best effort: errors are
 * ignored (the question itself reports any problem).
 */
export function warmUpOllama(serverUrl: string, model: string): void {
  const base = serverUrl.trim().replace(/\/+$/, '').replace(/\/v1$/, '')
  if (!base || !model.trim()) return
  void fetch(`${base}/api/generate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model: model.trim(), keep_alive: OLLAMA_KEEP_ALIVE }),
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
  }).catch(() => undefined)
}

export const OLLAMA_KEEP_ALIVE = '1h'

// ------------------------------------------------------------------- streamed claims

/**
 * Finds complete claim objects in a JSON reply while it is written (mirror of the backend's
 * `ClaimScanner` in `app/answers/stream.py`).
 */
export class ClaimScanner {
  private text = ''
  private pos = -1
  private depth = 0
  private start = -1
  private inString = false
  private escaped = false
  private done = false

  feed(chunk: string): unknown[] {
    this.text += chunk
    if (this.done) return []
    if (this.pos < 0) {
      let from = 0
      if (this.text.includes('<think>')) {
        const end = this.text.indexOf('</think>')
        if (end < 0) return []
        from = end + '</think>'.length
      }
      const match = /"claims"\s*:\s*\[/.exec(this.text.slice(from))
      if (!match) return []
      this.pos = from + match.index + match[0].length
    }
    const found: unknown[] = []
    const text = this.text
    let i = this.pos
    while (i < text.length) {
      const ch = text[i]
      if (this.inString) {
        if (this.escaped) this.escaped = false
        else if (ch === '\\') this.escaped = true
        else if (ch === '"') this.inString = false
      } else if (ch === '"') {
        this.inString = true
      } else if (ch === '{') {
        if (this.depth === 0) this.start = i
        this.depth++
      } else if (ch === '}') {
        this.depth--
        if (this.depth === 0 && this.start >= 0) {
          try {
            found.push(JSON.parse(text.slice(this.start, i + 1)))
          } catch {
            // not a complete object after all
          }
          this.start = -1
        }
      } else if (ch === ']' && this.depth === 0) {
        this.done = true
        i++
        break
      }
      i++
    }
    this.pos = i
    return found
  }
}

export interface EvidencePassage {
  id: string // E1, E2…
  chunk_id: string
  document_id: string
  filename: string
  page: number | null
  heading: string | null
  text: string
}

export interface PreviewClaim {
  text: string
  sources: number[]
  citations: Citation[]
}

const MIN_QUOTE_CHARS = 10

/**
 * Checks streamed claims against the passages the server gave, numbering sources [1], [2]…
 * in order of first use (as the server does). Only claims whose quotes are found are shown.
 */
export class PreviewChecker {
  private readonly passages: Map<string, EvidencePassage>
  private readonly numbers = new Map<string, number>()
  private readonly citations: Citation[] = []

  constructor(evidence: EvidencePassage[]) {
    this.passages = new Map(evidence.map((p) => [p.id.toUpperCase(), p]))
  }

  add(value: unknown): PreviewClaim | null {
    if (!value || typeof value !== 'object') return null
    const { text, citations } = value as { text?: unknown; citations?: unknown }
    if (typeof text !== 'string' || !text.trim() || !Array.isArray(citations)) return null
    const sources: number[] = []
    for (const raw of citations) {
      if (!raw || typeof raw !== 'object') continue
      const { id, quote } = raw as { id?: unknown; quote?: unknown }
      if (typeof id !== 'string' || typeof quote !== 'string') continue
      const passage = this.passages.get(id.trim().toUpperCase())
      if (!passage || quote.replace(/\s+/g, '').length < MIN_QUOTE_CHARS) continue
      if (findQuote(passage.text, quote).length === 0) continue
      let number = this.numbers.get(passage.id)
      if (number === undefined) {
        number = this.numbers.size + 1
        this.numbers.set(passage.id, number)
        this.citations.push({
          number,
          chunk_id: passage.chunk_id,
          document_id: passage.document_id,
          filename: passage.filename,
          page: passage.page,
          heading: passage.heading,
          quote,
        })
      }
      if (!sources.includes(number)) sources.push(number)
    }
    if (sources.length === 0) return null
    return {
      text: text.trim(),
      sources,
      citations: this.citations.filter((c) => sources.includes(c.number)),
    }
  }
}
