import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { CONV, citation, document, message, NOW, passage, WS } from '../test/fixtures'
import { API, problem, sse } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

const question = { ...message(), id: 'm-q', role: 'user' as const, content: 'How much leave?', status: null, claims: [], citations: [] }

function askHandlers() {
  server.use(
    http.get(`${API}/workspaces/:ws/documents`, () => HttpResponse.json([document()])),
    http.post(`${API}/workspaces/:ws/conversations`, () =>
      HttpResponse.json({ id: CONV, title: 'New conversation', created_at: NOW, updated_at: NOW }, { status: 201 }),
    ),
    http.post(`${API}/workspaces/:ws/conversations/:id/messages/stream`, () => {
      const answer = message()
      return sse(
        [
          ['stage', { stage: 'searching' }],
          ['stage', { stage: 'writing' }],
          ['claim', { ...answer.claims[0], citations: answer.citations }],
          ['done', { question, answer }],
        ],
        120,
      )
    }),
    http.get(`${API}/workspaces/:ws/conversations/:id`, () =>
      HttpResponse.json({ id: CONV, title: 'How much leave?', created_at: NOW, updated_at: NOW, messages: [question, message()] }),
    ),
    http.get(`${API}/workspaces/:ws/documents/:doc/chunks/:chunk`, () => HttpResponse.json(passage)),
  )
}

describe('ChatPage', () => {
  it('asks, shows the question at once, then the answer; a citation opens the passage', async () => {
    const user = userEvent.setup()
    askHandlers()
    const { router } = renderApp(`/w/${WS}/chat`)

    const box = await screen.findByLabelText('Your question')
    await user.type(box, 'How much leave?{Enter}')
    // Optimistic question and progress indicator while the answer is generated.
    expect(screen.getByTestId('question')).toHaveTextContent('How much leave?')
    expect(screen.getByText('Searching your documents…')).toBeInTheDocument()
    expect(await screen.findByText('Writing an answer from the passages found…')).toBeInTheDocument()
    // A verified point shows before the answer is complete.
    const progress = await screen.findByTestId('answer-in-progress')
    expect(await within(progress).findByText('Employees get twenty-five days of paid leave.')).toBeInTheDocument()

    const answer = await screen.findByTestId('answer')
    expect(answer).toHaveAttribute('data-status', 'answered')
    expect(router.state.location.pathname).toBe(`/w/${WS}/chat/${CONV}`)

    await user.click(within(answer).getByRole('button', { name: /^Source 1:/ }))
    const panel = await screen.findByTestId('evidence-panel')
    const cited = await within(panel).findByTestId('cited-passage')
    expect(cited.querySelector('mark')).toHaveTextContent('Twenty-five days of paid leave')
    expect(panel).toHaveTextContent('Welcome to the handbook.') // passage before
    expect(panel).toHaveTextContent('Travel is booked in the portal.') // passage after

    await user.keyboard('{Escape}')
    expect(screen.queryByTestId('evidence-panel')).not.toBeInTheDocument()
  })

  it('on small screens the history opens in a drawer that closes when a conversation is chosen', async () => {
    const user = userEvent.setup()
    askHandlers()
    server.use(
      http.get(`${API}/workspaces/:ws/conversations`, () =>
        HttpResponse.json([{ id: CONV, title: 'How much leave?', created_at: NOW, updated_at: NOW }]),
      ),
    )
    const { router } = renderApp(`/w/${WS}/chat`)

    await user.click(await screen.findByRole('button', { name: 'History' }))
    const drawer = await screen.findByRole('dialog', { name: 'Your conversations' })
    await user.click(await within(drawer).findByRole('link', { name: /How much leave\?/ }))

    expect(router.state.location.pathname).toBe(`/w/${WS}/chat/${CONV}`)
    expect(screen.queryByRole('dialog', { name: 'Your conversations' })).not.toBeInTheDocument()
  })

  it('Shift+Enter adds a line instead of sending', async () => {
    const user = userEvent.setup()
    askHandlers()
    renderApp(`/w/${WS}/chat`)
    const box = await screen.findByLabelText('Your question')
    await user.type(box, 'line one{Shift>}{Enter}{/Shift}line two')
    expect(box).toHaveValue('line one\nline two')
    expect(screen.queryByTestId('question')).not.toBeInTheDocument()
  })

  it('keeps the question and offers a retry when asking fails', async () => {
    const user = userEvent.setup()
    askHandlers()
    server.use(
      http.post(`${API}/workspaces/:ws/conversations/:id/messages/stream`, () =>
        sse([
          ['stage', { stage: 'searching' }],
          ['error', { status: 503, title: 'Service unavailable', detail: 'Search is temporarily unavailable.' }],
        ]),
      ),
    )
    renderApp(`/w/${WS}/chat`)
    await user.type(await screen.findByLabelText('Your question'), 'How much leave?{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('Search is temporarily unavailable.')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('shows the hourly question limit without a retry button', async () => {
    const user = userEvent.setup()
    askHandlers()
    server.use(
      http.post(`${API}/workspaces/:ws/conversations/:id/messages/stream`, () =>
        problem(429, 'You have asked 30 questions in the last hour, the limit for this demo. Try again in 12 min.'),
      ),
    )
    renderApp(`/w/${WS}/chat`)
    await user.type(await screen.findByLabelText('Your question'), 'How much leave?{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again in 12 min.')
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it('says when a cited document has been deleted, showing the saved quote', async () => {
    const user = userEvent.setup()
    const deleted = { ...citation, chunk_id: null, document_id: null }
    server.use(
      http.get(`${API}/workspaces/:ws/conversations/:id`, () =>
        HttpResponse.json({
          id: CONV,
          title: 'How much leave?',
          created_at: NOW,
          updated_at: NOW,
          messages: [question, message({ citations: [deleted] })],
        }),
      ),
    )
    renderApp(`/w/${WS}/chat/${CONV}`)
    await user.click(await screen.findByRole('button', { name: /^Source 1:/ }))
    const panel = await screen.findByTestId('evidence-panel')
    expect(panel).toHaveTextContent('has been deleted')
    expect(panel).toHaveTextContent('“twenty-five days of paid leave”')
  })

  it('points to the sources page when nothing is indexed yet', async () => {
    renderApp(`/w/${WS}/chat`)
    expect(await screen.findByText(/No indexed documents yet/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Add some first' })).toHaveAttribute('href', `/w/${WS}/sources`)
  })
})
