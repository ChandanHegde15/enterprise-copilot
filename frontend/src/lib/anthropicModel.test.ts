import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { server } from '../test/server'
import { endpointFor } from './askWithBrowserModel'
import { BrowserModelError, listModels, streamChat } from './browserModel'
import { DEFAULT_SETTINGS } from './modelSettings'

const API = 'https://api.anthropic.com'
const endpoint = endpointFor({ ...DEFAULT_SETTINGS, kind: 'cloud', provider: 'anthropic', cloudModel: 'claude-opus-5-5', apiKey: 'sk-ant-test' })

/** A Messages API event stream that writes `reply` in pieces. */
function messageStream(reply: string, stopReason = 'end_turn') {
  const message = {
    id: 'msg_1', type: 'message', role: 'assistant', model: 'claude-opus-5-5', content: [],
    stop_reason: null, stop_sequence: null, usage: { input_tokens: 10, output_tokens: 0 },
  }
  const events: [string, unknown][] = [
    ['message_start', { type: 'message_start', message }],
    ['content_block_start', { type: 'content_block_start', index: 0, content_block: { type: 'text', text: '' } }],
    ...[...reply.matchAll(/.{1,8}/gs)].map(([piece]): [string, unknown] => [
      'content_block_delta', { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: piece } },
    ]),
    ['content_block_stop', { type: 'content_block_stop', index: 0 }],
    ['message_delta', { type: 'message_delta', delta: { stop_reason: stopReason, stop_sequence: null }, usage: { output_tokens: 5 } }],
    ['message_stop', { type: 'message_stop' }],
  ]
  const body = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('')
  return new HttpResponse(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

describe('Anthropic provider', () => {
  it('streams a reply through the Messages API with the key only in Anthropic headers', async () => {
    let sent: { headers: Headers; body: Record<string, unknown>; credentials: RequestCredentials } | null = null
    server.use(
      http.post(`${API}/v1/messages`, async ({ request }) => {
        sent = { headers: request.headers, body: (await request.json()) as Record<string, unknown>, credentials: request.credentials }
        return messageStream('{"claims": [], "insufficient_evidence": true}')
      }),
    )
    const pieces: string[] = []
    const reply = await streamChat(
      endpoint,
      [{ role: 'system', content: 'Answer from the evidence.' }, { role: 'user', content: 'What is the refund window?' }],
      (piece) => pieces.push(piece),
    )
    expect(reply).toBe('{"claims": [], "insufficient_evidence": true}')
    expect(pieces.length).toBeGreaterThan(1)
    expect(sent!.headers.get('authorization')).toBe('Bearer sk-ant-test')
    expect(sent!.headers.get('anthropic-dangerous-direct-browser-access')).toBe('true')
    expect(sent!.headers.get('cookie')).toBeNull()
    expect(sent!.body).toMatchObject({
      model: 'claude-opus-5-5',
      system: 'Answer from the evidence.',
      messages: [{ role: 'user', content: 'What is the refund window?' }],
      stream: true,
      fallbacks: 'default',
    })
    expect(sent!.body).not.toHaveProperty('temperature')
  })

  it('maps a refused key, a cut-off reply and a refusal to the usual error codes', async () => {
    server.use(http.post(`${API}/v1/messages`, () => HttpResponse.json({ type: 'error', error: { type: 'authentication_error', message: 'bad key' } }, { status: 401 })))
    await expect(streamChat(endpoint, [{ role: 'user', content: 'q' }], () => {})).rejects.toMatchObject({ code: 'http_error', status: 401 })

    server.use(http.post(`${API}/v1/messages`, () => messageStream('{"claims": [', 'max_tokens')))
    await expect(streamChat(endpoint, [{ role: 'user', content: 'q' }], () => {})).rejects.toMatchObject({ code: 'truncated' })

    server.use(http.post(`${API}/v1/messages`, () => messageStream('', 'refusal')))
    const error = await streamChat(endpoint, [{ role: 'user', content: 'q' }], () => {}).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(BrowserModelError)
    expect((error as BrowserModelError).code).toBe('empty_reply')
  })

  it('tests the connection by listing the models the key can use', async () => {
    server.use(
      http.get(`${API}/v1/models`, () =>
        HttpResponse.json({ data: [{ id: 'claude-opus-5-5', type: 'model', display_name: 'Claude Opus 5.5', created_at: '2026-01-01T00:00:00Z' }], has_more: false, first_id: 'claude-opus-5-5', last_id: 'claude-opus-5-5' }),
      ),
    )
    expect(await listModels(endpoint)).toEqual(['claude-opus-5-5'])
  })
})
