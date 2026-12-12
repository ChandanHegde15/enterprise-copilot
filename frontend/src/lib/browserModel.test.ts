import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { chatStream } from '../test/handlers'
import { server } from '../test/server'
import { BrowserModelError, ClaimScanner, listModels, PreviewChecker, streamChat, warmUpOllama, type EvidencePassage } from './browserModel'
import { getModelSettings, localApiBase, reloadModelSettings, saveModelSettings, DEFAULT_SETTINGS } from './modelSettings'

const OLLAMA = 'http://127.0.0.1:11434/v1'
const passage: EvidencePassage = {
  id: 'E1',
  chunk_id: 'c1',
  document_id: 'd1',
  filename: 'handbook.md',
  page: 2,
  heading: 'Leave',
  text: 'Every employee receives twenty-five days of paid leave per year.',
}
const REPLY = JSON.stringify({
  insufficient_evidence: false,
  claims: [
    { text: 'Employees get 25 days of leave.', citations: [{ id: 'E1', quote: 'twenty-five days of paid leave' }] },
    { text: 'Leave never expires.', citations: [{ id: 'E1', quote: 'leave is kept forever and ever' }] },
    { text: 'Invented source.', citations: [{ id: 'E7', quote: 'twenty-five days of paid leave' }] },
  ],
})

describe('ClaimScanner', () => {
  it('finds each claim as soon as it is complete, however the text is cut', () => {
    for (const size of [1, 3, 17, 1000]) {
      const scanner = new ClaimScanner()
      const found: unknown[] = []
      for (let i = 0; i < REPLY.length; i += size) found.push(...scanner.feed(REPLY.slice(i, i + size)))
      expect(found).toHaveLength(3)
    }
  })

  it('skips a thinking block and braces inside strings', () => {
    const scanner = new ClaimScanner()
    const found = scanner.feed('<think>{"claims": [{"x": 1}]}</think>{"claims": [{"text": "a } b {", "citations": []}]}')
    expect(found).toEqual([{ text: 'a } b {', citations: [] }])
  })
})

describe('PreviewChecker', () => {
  it('shows only claims whose quote is in a passage the server gave', () => {
    const checker = new PreviewChecker([passage])
    const scanner = new ClaimScanner()
    const shown = scanner.feed(REPLY).map((v) => checker.add(v)).filter(Boolean)
    expect(shown).toHaveLength(1)
    expect(shown[0]).toMatchObject({ text: 'Employees get 25 days of leave.', sources: [1] })
    expect(shown[0]?.citations[0]).toMatchObject({ number: 1, chunk_id: 'c1', filename: 'handbook.md' })
  })
})

describe('streamChat', () => {
  it('streams the reply from a local Ollama server with thinking off and JSON mode', async () => {
    let body: Record<string, unknown> = {}
    let auth: string | null = 'unset'
    server.use(
      http.post(`${OLLAMA}/chat/completions`, async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>
        auth = request.headers.get('authorization')
        return chatStream(REPLY)
      }),
    )
    const pieces: string[] = []
    const text = await streamChat({ baseUrl: OLLAMA, model: 'qwen3:4b', ollama: true }, [{ role: 'user', content: 'hi' }], (p) => pieces.push(p))
    expect(text).toBe(REPLY)
    expect(pieces.length).toBeGreaterThan(5)
    expect(body).toMatchObject({ model: 'qwen3:4b', stream: true, reasoning_effort: 'none', response_format: { type: 'json_object' } })
    expect(auth).toBeNull() // no key for a local model
  })

  it('asks again without JSON mode when the server rejects it', async () => {
    const formats: unknown[] = []
    server.use(
      http.post('https://api.example.test/v1/chat/completions', async ({ request }) => {
        const body = (await request.json()) as { response_format?: unknown }
        formats.push(body.response_format)
        return body.response_format ? HttpResponse.json({ error: 'unsupported' }, { status: 400 }) : chatStream(REPLY)
      }),
    )
    const text = await streamChat({ baseUrl: 'https://api.example.test/v1', model: 'm', apiKey: 'sk-test' }, [], () => {})
    expect(text).toBe(REPLY)
    expect(formats).toEqual([{ type: 'json_object' }, undefined])
  })

  it.each([
    [401, 'http_error', /refused the API key/],
    [404, 'http_error', /does not know this model/],
    [429, 'http_error', /rate limit or quota/],
  ])('explains HTTP %i', async (status, code, message) => {
    server.use(http.post(`${OLLAMA}/chat/completions`, () => HttpResponse.json({}, { status })))
    const error = await streamChat({ baseUrl: OLLAMA, model: 'm' }, [], () => {}).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(BrowserModelError)
    expect((error as BrowserModelError).code).toBe(code)
    expect((error as BrowserModelError).message).toMatch(message)
  })

  it('reports a cut-off reply, an empty reply and an unreachable server', async () => {
    server.use(http.post(`${OLLAMA}/chat/completions`, () => chatStream('{"claims": [', { finish: 'length' })))
    await expect(streamChat({ baseUrl: OLLAMA, model: 'm' }, [], () => {})).rejects.toMatchObject({ code: 'truncated' })

    server.use(http.post(`${OLLAMA}/chat/completions`, () => chatStream('<think>hmm</think>  ')))
    await expect(streamChat({ baseUrl: OLLAMA, model: 'm' }, [], () => {})).rejects.toMatchObject({ code: 'empty_reply' })

    server.use(http.post(`${OLLAMA}/chat/completions`, () => HttpResponse.error()))
    await expect(streamChat({ baseUrl: OLLAMA, model: 'm' }, [], () => {})).rejects.toMatchObject({ code: 'unreachable' })
  })

  it('lists the models of a server to test the connection', async () => {
    server.use(http.get(`${OLLAMA}/models`, () => HttpResponse.json({ data: [{ id: 'qwen3:4b' }, { id: 'llama3.2' }] })))
    expect(await listModels({ baseUrl: OLLAMA })).toEqual(['qwen3:4b', 'llama3.2'])
  })
})

describe('model settings', () => {
  it('keeps the API key in this tab only unless it is remembered', () => {
    saveModelSettings({ ...DEFAULT_SETTINGS, kind: 'cloud', apiKey: 'sk-secret' })
    expect(sessionStorage.getItem('ec-model-key')).toBe('sk-secret')
    expect(localStorage.getItem('ec-model-key')).toBeNull()
    expect(localStorage.getItem('ec-model')).not.toContain('sk-secret')

    saveModelSettings({ ...getModelSettings(), rememberKey: true })
    expect(localStorage.getItem('ec-model-key')).toBe('sk-secret')
    expect(sessionStorage.getItem('ec-model-key')).toBeNull()

    sessionStorage.clear()
    reloadModelSettings()
    expect(getModelSettings()).toMatchObject({ kind: 'cloud', apiKey: 'sk-secret', rememberKey: true })
  })

  it('adds /v1 to an Ollama address', () => {
    expect(localApiBase('http://127.0.0.1:11434')).toBe(OLLAMA)
    expect(localApiBase('http://127.0.0.1:11434/v1/')).toBe(OLLAMA)
  })
})

describe('warmUpOllama', () => {
  it("asks Ollama's native API to load the model and keep it for an hour", async () => {
    let sent: unknown = null
    server.use(
      http.post('http://127.0.0.1:11434/api/generate', async ({ request }) => {
        sent = await request.json()
        return HttpResponse.json({ done: true })
      }),
    )
    warmUpOllama('http://127.0.0.1:11434/v1/', 'qwen3:4b')
    await expect.poll(() => sent).toEqual({ model: 'qwen3:4b', keep_alive: '1h' })
  })

  it('ignores a server that is not running', async () => {
    server.use(http.post('http://127.0.0.1:11434/api/generate', () => HttpResponse.error()))
    expect(() => warmUpOllama('http://127.0.0.1:11434', 'qwen3:4b')).not.toThrow()
  })
})
