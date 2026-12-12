/**
 * Anthropic as the visitor's own cloud model, through Anthropic's official SDK.
 *
 * Same contract as the OpenAI-compatible path in `browserModel.ts`: the server built the prompt;
 * this file only sends it with the visitor's key and streams the reply back. The SDK is loaded
 * on first use, so visitors who never pick Anthropic do not download it.
 */
import type Anthropic from '@anthropic-ai/sdk'
import { BrowserModelError, MODEL_TIMEOUT_MS, type ChatMessage, type ModelEndpoint } from './browserModel'

async function client(endpoint: Pick<ModelEndpoint, 'baseUrl' | 'apiKey'>): Promise<Anthropic> {
  const { default: AnthropicClient } = await import('@anthropic-ai/sdk')
  return new AnthropicClient({
    apiKey: endpoint.apiKey ?? '',
    baseURL: endpoint.baseUrl,
    // The key is the visitor's own, typed into this page and sent only to Anthropic.
    dangerouslyAllowBrowser: true,
    timeout: MODEL_TIMEOUT_MS,
    maxRetries: 1,
    fetchOptions: { credentials: 'omit', referrerPolicy: 'no-referrer' }, // never send this site's cookies
  })
}

/** Turn an SDK error into the same error codes the server understands. */
async function toBrowserError(error: unknown, signal?: AbortSignal): Promise<unknown> {
  const sdk = await import('@anthropic-ai/sdk')
  if (error instanceof BrowserModelError) return error
  if (error instanceof sdk.APIUserAbortError) {
    if (signal?.aborted) return new DOMException('Cancelled', 'AbortError')
    return new BrowserModelError('timeout', 'The model took too long to answer.')
  }
  if (error instanceof sdk.APIConnectionTimeoutError) {
    return new BrowserModelError('timeout', 'The model took too long to answer.')
  }
  if (error instanceof sdk.APIConnectionError) {
    return new BrowserModelError('unreachable', 'Anthropic could not be reached from this browser.')
  }
  if (error instanceof sdk.AuthenticationError || error instanceof sdk.PermissionDeniedError) {
    return new BrowserModelError('http_error', 'Anthropic refused the API key.', error.status)
  }
  if (error instanceof sdk.NotFoundError) {
    return new BrowserModelError('http_error', 'Anthropic does not know this model name.', 404)
  }
  if (error instanceof sdk.RateLimitError) {
    return new BrowserModelError('http_error', 'Anthropic says you are over your rate limit or quota.', 429)
  }
  if (error instanceof sdk.APIError) {
    const status = typeof error.status === 'number' ? error.status : null
    return new BrowserModelError('http_error', `Anthropic answered with HTTP ${status ?? 'error'}.`, status)
  }
  return new BrowserModelError('bad_response', 'Anthropic sent an unexpected reply.')
}

export async function streamAnthropic(
  endpoint: ModelEndpoint,
  messages: ChatMessage[],
  onText: (piece: string) => void,
  signal?: AbortSignal,
): Promise<string> {
  try {
    const anthropic = await client(endpoint)
    const system = messages.filter((m) => m.role === 'system').map((m) => m.content).join('\n\n')
    const stream = anthropic.beta.messages.stream(
      {
        model: endpoint.model,
        max_tokens: 16000,
        ...(system ? { system } : {}),
        messages: messages.filter((m) => m.role === 'user').map((m) => ({ role: 'user' as const, content: m.content })),
        // Grounded answers from given passages: little reasoning needed, so keep it quick.
        output_config: { effort: 'low' },
        // If the model declines, Anthropic retries on a suitable model instead of failing.
        betas: ['server-side-fallback-2026-07-01'],
        fallbacks: 'default',
      },
      { signal },
    )
    let text = ''
    stream.on('text', (piece) => {
      text += piece
      onText(piece)
    })
    const message = await stream.finalMessage()
    if (message.stop_reason === 'max_tokens') throw new BrowserModelError('truncated', 'The reply was cut off (too long).')
    if (message.stop_reason === 'refusal') throw new BrowserModelError('empty_reply', 'The model declined to answer this question.')
    if (!text.trim()) throw new BrowserModelError('empty_reply', 'The model sent an empty reply.')
    return text
  } catch (error) {
    throw await toBrowserError(error, signal)
  }
}

/** Check the key and list the models it can use. */
export async function listAnthropicModels(endpoint: Pick<ModelEndpoint, 'baseUrl' | 'apiKey'>): Promise<string[]> {
  try {
    const anthropic = await client(endpoint)
    const page = await anthropic.models.list({ limit: 100 }, { timeout: 10_000, maxRetries: 0 })
    return page.data.map((m) => m.id)
  } catch (error) {
    throw await toBrowserError(error)
  }
}
