/** Module 11: answers written by the visitor's own model, called from the browser. */
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { DEFAULT_SETTINGS, saveModelSettings } from '../lib/modelSettings'
import { CHUNK, CONV, DOC, document, message, NOW, workspace, WS } from '../test/fixtures'
import { API, chatStream } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

const OLLAMA = 'http://127.0.0.1:11434/v1'
const GROQ = 'https://api.groq.com/openai/v1'
const question = { ...message(), id: 'm-q', role: 'user' as const, content: 'How much leave?', status: null, claims: [], citations: [] }
const PASSAGE = 'Every employee receives twenty-five days of paid leave per year.'
const REPLY = JSON.stringify({
  insufficient_evidence: false,
  claims: [{ text: 'Employees get twenty-five days of paid leave.', citations: [{ id: 'E1', quote: 'twenty-five days of paid leave' }] }],
})
const PROMPT = [
  { role: 'system', content: 'You are a company knowledge assistant.' },
  { role: 'user', content: `Evidence passages:\n\n<evidence id="E1">\n${PASSAGE}\n</evidence>\n\nQuestion: How much leave?` },
]

interface Seen {
  prepare?: { question: string; model_kind: string }
  complete?: { ticket: string; reply: string | null; model: string; error: string | null }
  model?: { body: Record<string, unknown>; auth: string | null }
  apiBodies: string[]
}

function handlers(seen: Seen, { modelUrl = OLLAMA, model = () => chatStream(REPLY) as Response, completeDelayMs = 0 } = {}) {
  server.use(
    http.get(`${API}/workspaces/:ws/documents`, () => HttpResponse.json([document()])),
    http.post(`${API}/workspaces/:ws/conversations`, () =>
      HttpResponse.json({ id: CONV, title: 'New conversation', created_at: NOW, updated_at: NOW }, { status: 201 }),
    ),
    http.post(`${API}/workspaces/:ws/conversations/:id/messages/prepare`, async ({ request }) => {
      const text = await request.text()
      seen.apiBodies.push(text)
      seen.prepare = JSON.parse(text) as Seen['prepare']
      return HttpResponse.json({
        answer: null,
        ticket: 'signed.ticket',
        messages: PROMPT,
        evidence: [{ id: 'E1', chunk_id: CHUNK, document_id: DOC, filename: 'handbook.pdf', page: 2, heading: 'Policies', text: PASSAGE }],
        expires_in: 600,
      })
    }),
    http.post(`${API}/workspaces/:ws/conversations/:id/messages/complete`, async ({ request }) => {
      const text = await request.text()
      seen.apiBodies.push(text)
      seen.complete = JSON.parse(text) as Seen['complete']
      await new Promise((resolve) => setTimeout(resolve, completeDelayMs))
      const answer = seen.complete!.error
        ? message({ status: 'fallback', fallback_reason: `model_${seen.complete!.error}`, model: 'extractive', prompt_version: null })
        : message({ model: 'browser-local:qwen3:4b', prompt_version: 'v2' })
      return HttpResponse.json({ question, answer }, { status: 201 })
    }),
    http.get(`${API}/workspaces/:ws/conversations/:id`, () =>
      HttpResponse.json({ id: CONV, title: 'How much leave?', created_at: NOW, updated_at: NOW, messages: [question, message()] }),
    ),
    http.post(`${modelUrl}/chat/completions`, async ({ request }) => {
      seen.model = { body: (await request.json()) as Record<string, unknown>, auth: request.headers.get('authorization') }
      return model()
    }),
  )
}

describe('Bring your own model', () => {
  it('answers with the local model: server prompt in, checked answer back', async () => {
    const user = userEvent.setup()
    saveModelSettings({ ...DEFAULT_SETTINGS, kind: 'local' })
    const seen: Seen = { apiBodies: [] }
    // The server's check takes a moment, so the preview can be seen before the stored answer.
    handlers(seen, { completeDelayMs: 400 })
    renderApp(`/w/${WS}/chat`)

    expect(await screen.findByTestId('model-badge')).toHaveTextContent('Local: qwen3:4b')
    await user.type(await screen.findByLabelText('Your question'), 'How much leave?{Enter}')

    // The verified point is previewed while the local model writes.
    const progress = await screen.findByTestId('answer-in-progress')
    expect(await within(progress).findByText(/Your model is writing the answer/)).toBeInTheDocument()
    expect(
      await within(progress).findByText('Employees get twenty-five days of paid leave.'),
    ).toBeInTheDocument()

    expect(await screen.findByTestId('answer')).toHaveAttribute('data-status', 'answered')
    expect(seen.prepare).toEqual({ question: 'How much leave?', model_kind: 'local' })
    // The browser forwarded the server's prompt unchanged, then returned the raw reply.
    expect(seen.model?.body.messages).toEqual(PROMPT)
    expect(seen.model?.body.reasoning_effort).toBe('none')
    expect(seen.complete).toEqual({ ticket: 'signed.ticket', reply: REPLY, model: 'qwen3:4b', error: null })
  })

  it('a model that fails still gives an answer: the server quotes passages', async () => {
    const user = userEvent.setup()
    saveModelSettings({ ...DEFAULT_SETTINGS, kind: 'local' })
    const seen: Seen = { apiBodies: [] }
    handlers(seen, { model: () => HttpResponse.error() as Response })
    renderApp(`/w/${WS}/chat`)

    await user.type(await screen.findByLabelText('Your question'), 'How much leave?{Enter}')

    expect(await screen.findByText('Your model could not answer')).toBeInTheDocument()
    await screen.findByTestId('answer')
    expect(seen.complete).toMatchObject({ ticket: 'signed.ticket', reply: null, error: 'unreachable' })
  })

  it('a cloud key goes only to the provider, never to the Enterprise Copilot server', async () => {
    const user = userEvent.setup()
    server.use(http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, allow_cloud_models: true }])))
    saveModelSettings({ ...DEFAULT_SETTINGS, kind: 'cloud', provider: 'groq', cloudModel: 'llama-3.3-70b-versatile', apiKey: 'gsk-secret-key' })
    const seen: Seen = { apiBodies: [] }
    handlers(seen, { modelUrl: GROQ })
    renderApp(`/w/${WS}/chat`)

    expect(await screen.findByTestId('model-badge')).toHaveTextContent('Groq: llama-3.3-70b-versatile')
    await user.type(await screen.findByLabelText('Your question'), 'How much leave?{Enter}')
    await screen.findByTestId('answer')

    expect(seen.model?.auth).toBe('Bearer gsk-secret-key')
    expect(seen.model?.body.reasoning_effort).toBeUndefined()
    expect(seen.prepare?.model_kind).toBe('cloud')
    expect(seen.apiBodies.join('\n')).not.toContain('gsk-secret-key')
    expect(seen.complete?.model).toBe('llama-3.3-70b-versatile')
  })

  it('the dialog: cloud keys are offered only where the owner allowed them', async () => {
    const user = userEvent.setup()
    server.use(http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role: 'member' }])))
    renderApp(`/w/${WS}/chat`)

    await user.click(await screen.findByTestId('model-badge'))
    const dialog = await screen.findByRole('dialog', { name: 'Answer model' })
    expect(within(dialog).getByRole('radio', { name: /My API key/ })).toBeDisabled()
    expect(dialog).toHaveTextContent('has not allowed cloud models')

    await user.click(within(dialog).getByRole('radio', { name: /My local model/ }))
    expect(within(dialog).getByLabelText('Server address')).toHaveValue('http://127.0.0.1:11434')
    // Ollama accepts pages served from this computer, so no OLLAMA_ORIGINS step is shown here
    // (the test page runs on localhost); the public site shows it with its own address.
    expect(dialog).not.toHaveTextContent('OLLAMA_ORIGINS')
    expect(dialog).toHaveTextContent('ollama pull qwen3:4b')

    server.use(http.get(`${OLLAMA}/models`, () => HttpResponse.json({ data: [{ id: 'qwen3:4b' }] })))
    await user.click(within(dialog).getByRole('button', { name: 'Test connection' }))
    expect(await within(dialog).findByText(/Connected/)).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await screen.findByTestId('model-badge')).toHaveTextContent('Local: qwen3:4b')
  })

  it('the dialog: with permission, a key can be entered and a warning names the provider', async () => {
    const user = userEvent.setup()
    server.use(http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, allow_cloud_models: true }])))
    renderApp(`/w/${WS}/chat`)

    await user.click(await screen.findByTestId('model-badge'))
    const dialog = await screen.findByRole('dialog', { name: 'Answer model' })
    await user.click(within(dialog).getByRole('radio', { name: /My API key/ }))
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled() // no key yet
    await user.type(within(dialog).getByLabelText('API key'), 'sk-abc')
    expect(dialog).toHaveTextContent('sent from your browser to OpenAI')
    expect(dialog).toHaveTextContent('never sent to the Enterprise Copilot server')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))

    expect(await screen.findByTestId('model-badge')).toHaveTextContent('OpenAI: gpt-4o-mini')
    expect(sessionStorage.getItem('ec-model-key')).toBe('sk-abc')
    expect(localStorage.getItem('ec-model-key')).toBeNull()
  })
})
