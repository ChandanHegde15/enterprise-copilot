import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'

import { citation, CONV, message, WS } from '../../test/fixtures'
import { API } from '../../test/handlers'
import { renderWithProviders } from '../../test/render'
import { server } from '../../test/server'
import { AnswerView } from './AnswerView'

function renderAnswer(overrides: Parameters<typeof message>[0] = {}, onOpen = vi.fn()) {
  renderWithProviders(
    <AnswerView
      workspaceId={WS}
      conversationId={CONV}
      message={message(overrides)}
      activeCitation={null}
      onOpenCitation={onOpen}
    />,
  )
  return onOpen
}

describe('AnswerView', () => {
  it('shows claims with clickable citation chips; hovering shows the quote', async () => {
    const user = userEvent.setup()
    const onOpen = renderAnswer()
    expect(screen.getByText('Employees get twenty-five days of paid leave.')).toBeInTheDocument()
    const chip = screen.getByRole('button', { name: /^Source 1: handbook\.pdf · page 2 · Policies/ })
    await user.hover(chip)
    expect(await screen.findByRole('tooltip')).toHaveTextContent('“twenty-five days of paid leave”')
    await user.click(chip)
    expect(onOpen).toHaveBeenCalledWith(citation)
  })

  it('shows "insufficient evidence" as a notice, not as an answer', () => {
    renderAnswer({
      status: 'insufficient_evidence',
      claims: [],
      citations: [],
      content: 'I could not find enough evidence.',
      fallback_reason: 'weak_evidence',
    })
    expect(screen.getByText('Not enough evidence to answer')).toBeInTheDocument()
    expect(screen.getByText(/No passage in this workspace/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Source/ })).not.toBeInTheDocument()
  })

  it('shows the fallback: model offline, with the cited passages', () => {
    renderAnswer({ status: 'fallback', model: 'extractive', fallback_reason: 'model_unreachable' })
    expect(screen.getByText('No generated answer')).toBeInTheDocument()
    expect(screen.getByText(/language model could not be reached/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Source 1:/ })).toBeInTheDocument()
  })

  it('presents passage-only answers calmly when the server has no model', () => {
    renderAnswer({ status: 'fallback', model: 'extractive', fallback_reason: 'llm_disabled' })
    expect(screen.getByText('Answered with quoted passages')).toBeInTheDocument()
    expect(screen.queryByText('No generated answer')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Source 1:/ })).toBeInTheDocument()
  })

  it('shows an answer with several points as a list', () => {
    renderAnswer({
      claims: [
        { text: 'Employees get twenty-five days of paid leave.', sources: [1] },
        { text: 'Unused days can be carried over.', sources: [1] },
      ],
    })
    const points = screen.getByTestId('answer-points')
    expect(points.querySelectorAll('li')).toHaveLength(2)
    expect(points).toHaveTextContent('Unused days can be carried over.')
  })

  it('shows a passage-only answer as quote cards with where each quote comes from', () => {
    renderAnswer({ status: 'fallback', model: 'extractive', fallback_reason: 'llm_disabled' })
    expect(screen.getByText('From your documents')).toBeInTheDocument()
    const card = screen.getByTestId('quote-card')
    expect(card).toHaveTextContent('“Employees get twenty-five days of paid leave.”')
    expect(card).toHaveTextContent('handbook.pdf · page 2 · Policies')
  })

  it('explains a question the documents do not mention', () => {
    renderAnswer({
      status: 'insufficient_evidence',
      claims: [],
      citations: [],
      fallback_reason: 'no_matching_passage',
    })
    expect(screen.getByText(/do not mention the main words/)).toBeInTheDocument()
  })

  it('shows what was searched for a follow-up question in the details', async () => {
    const user = userEvent.setup()
    renderAnswer({ search_query: 'How much leave? and for part-timers?' })
    await user.click(screen.getByRole('button', { name: 'Details' }))
    expect(screen.getByText('Searched for')).toBeInTheDocument()
    expect(screen.getByText('How much leave? and for part-timers?')).toBeInTheDocument()
  })

  it('marks a citation whose document was deleted', () => {
    renderAnswer({ citations: [{ ...citation, chunk_id: null, document_id: null }] })
    expect(screen.getByText('(document deleted)')).toBeInTheDocument()
  })

  it('sends feedback and shows the details', async () => {
    const user = userEvent.setup()
    const sent: unknown[] = []
    server.use(
      http.post(`${API}/workspaces/:ws/messages/:id/feedback`, async ({ request, params }) => {
        const body = (await request.json()) as { rating: number; comment: string | null }
        sent.push(body)
        return HttpResponse.json({ message_id: params.id, rating: body.rating, comment: body.comment })
      }),
    )
    renderAnswer()
    await user.click(screen.getByRole('button', { name: 'Not helpful' }))
    await user.type(await screen.findByPlaceholderText(/What was wrong/), 'Missing the carry-over rule')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(sent).toHaveLength(2))
    expect(sent).toEqual([
      { rating: -1, comment: null },
      { rating: -1, comment: 'Missing the carry-over rule' },
    ])
    await user.click(screen.getByRole('button', { name: 'Details' }))
    expect(screen.getByText('qwen3:4b')).toBeInTheDocument()
    expect(screen.getByText('5.4 s')).toBeInTheDocument()
  })
})
