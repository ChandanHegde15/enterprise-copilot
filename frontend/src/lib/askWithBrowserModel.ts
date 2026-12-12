/**
 * One question answered by the visitor's own model (Module 11).
 *
 * 1. `prepare`: the server searches the workspace and builds the prompt (or answers at once
 *    when the documents do not cover the question).
 * 2. This browser sends the server's prompt to the chosen model and previews each claim whose
 *    quote is found in the given passages.
 * 3. `complete`: the server checks the reply's citations and stores the answer, which replaces
 *    the preview. If the model failed, the server answers with quoted passages instead.
 */
import { api, type AskResponse, type AskStreamHandlers, type PrepareResponse } from '../api/client'
import { BrowserModelError, ClaimScanner, PreviewChecker, streamChat, type ModelEndpoint } from './browserModel'
import { localApiBase, providerById, type ModelSettings } from './modelSettings'

export interface BrowserAskHandlers extends AskStreamHandlers {
  /** The model failed; the server will answer with quoted passages instead. */
  onModelError?: (error: BrowserModelError) => void
}

export function endpointFor(settings: ModelSettings): ModelEndpoint {
  if (settings.kind === 'local') {
    return { baseUrl: localApiBase(settings.localUrl), model: settings.localModel.trim(), ollama: true }
  }
  const provider = providerById(settings.provider)
  return {
    baseUrl: provider.baseUrl,
    model: settings.cloudModel.trim(),
    apiKey: settings.apiKey.trim(),
    anthropic: provider.anthropic === true,
  }
}

export async function askWithBrowserModel(
  workspaceId: string,
  conversationId: string,
  question: string,
  settings: ModelSettings,
  handlers: BrowserAskHandlers = {},
  signal?: AbortSignal,
): Promise<AskResponse> {
  if (settings.kind === 'none') throw new Error('No browser model is selected.')
  const base = `/workspaces/${workspaceId}/conversations/${conversationId}/messages`
  const prepared = await api<PrepareResponse>(`${base}/prepare`, {
    method: 'POST',
    body: { question, model_kind: settings.kind },
    signal,
  })
  if (prepared.answer) return prepared.answer
  if (!prepared.ticket) throw new Error('The server did not prepare the answer.')

  handlers.onStage?.('writing')
  const endpoint = endpointFor(settings)
  const scanner = new ClaimScanner()
  const checker = new PreviewChecker(prepared.evidence)
  let reply: string | null = null
  let error: BrowserModelError['code'] | null = null
  try {
    reply = await streamChat(
      endpoint,
      prepared.messages,
      (piece) => {
        for (const value of scanner.feed(piece)) {
          const claim = checker.add(value)
          if (claim) handlers.onClaim?.(claim)
        }
      },
      signal,
    )
  } catch (caught) {
    if (!(caught instanceof BrowserModelError)) throw caught
    error = caught.code
    handlers.onModelError?.(caught)
  }
  return api<AskResponse>(`${base}/complete`, {
    method: 'POST',
    body: { ticket: prepared.ticket, reply, model: endpoint.model || 'unknown', error },
    signal,
  })
}
