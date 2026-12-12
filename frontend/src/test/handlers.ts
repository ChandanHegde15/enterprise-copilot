import { http, HttpResponse } from 'msw'

import { members, me, usage, workspace } from './fixtures'

const API = '*/api/v1'

export function problem(status: number, detail: string) {
  return HttpResponse.json(
    { type: 'about:blank', title: 'Error', status, detail },
    { status, headers: { 'Content-Type': 'application/problem+json' } },
  )
}

/** A server-sent-events response like `…/messages/stream`: `[event, data]` pairs, each sent
 * after `gapMs`, so a test can see the answer while it is made. */
export function sse(events: [string, unknown][], gapMs = 40) {
  const encoder = new TextEncoder()
  const body = new ReadableStream<Uint8Array>({
    async start(controller) {
      for (const [name, data] of events) {
        await new Promise((resolve) => setTimeout(resolve, gapMs))
        controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`))
      }
      controller.close()
    },
  })
  return new HttpResponse(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

/** A streamed OpenAI-compatible chat completion (what Ollama and cloud providers send): the
 * reply cut into pieces, then `finish` and `[DONE]`. */
export function chatStream(reply: string, { pieceChars = 12, gapMs = 15, finish = 'stop' } = {}) {
  const encoder = new TextEncoder()
  const body = new ReadableStream<Uint8Array>({
    async start(controller) {
      for (let i = 0; i < reply.length; i += pieceChars) {
        await new Promise((resolve) => setTimeout(resolve, gapMs))
        const event = { choices: [{ index: 0, delta: { content: reply.slice(i, i + pieceChars) }, finish_reason: null }] }
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`))
      }
      const last = { choices: [{ index: 0, delta: {}, finish_reason: finish }] }
      controller.enqueue(encoder.encode(`data: ${JSON.stringify(last)}\n\ndata: [DONE]\n\n`))
      controller.close()
    },
  })
  return new HttpResponse(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

/** A signed-in owner with one workspace and nothing in it. Tests override what they need. */
export const baseHandlers = [
  http.get(`${API}/auth/me`, () => HttpResponse.json(me)),
  http.get(`${API}/auth/providers`, () => HttpResponse.json({ google: false, dev_login: true })),
  http.get(`${API}/workspaces`, () => HttpResponse.json([workspace])),
  http.get(`${API}/usage`, () => HttpResponse.json(usage())),
  http.get(`${API}/workspaces/:ws/members`, () => HttpResponse.json(members)),
  http.get(`${API}/workspaces/:ws/documents`, () => HttpResponse.json([])),
  http.get(`${API}/workspaces/:ws/sources`, () => HttpResponse.json([])),
  http.get(`${API}/workspaces/:ws/conversations`, () => HttpResponse.json([])),
]

export { API }
