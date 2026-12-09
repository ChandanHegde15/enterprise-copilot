import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { document, WS } from '../test/fixtures'
import { API, problem } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

describe('SourcesPage', () => {
  it('polls while a document is indexing and updates its status', async () => {
    let calls = 0
    server.use(
      http.get(`${API}/workspaces/:ws/documents`, () => {
        calls += 1
        return HttpResponse.json([document({ status: calls === 1 ? 'ready' : 'indexed' })])
      }),
    )
    renderApp(`/w/${WS}/sources`)
    const row = await screen.findByTestId('document-row')
    expect(within(row).getByText('Indexing')).toBeInTheDocument()
    expect(await within(row).findByText('Indexed', {}, { timeout: 4000 })).toBeInTheDocument()
  })

  it('shows the server error for a failed document and retries it', async () => {
    const user = userEvent.setup()
    const failed = document({ status: 'failed', error: 'Indexing failed: search is unavailable.' })
    server.use(
      http.get(`${API}/workspaces/:ws/documents`, () => HttpResponse.json([failed])),
      http.post(`${API}/workspaces/:ws/documents/:doc/reindex`, () =>
        HttpResponse.json({ ...failed, status: 'ready', error: null }, { status: 202 }),
      ),
    )
    renderApp(`/w/${WS}/sources`)
    const row = await screen.findByTestId('document-row')
    expect(within(row).getByRole('alert')).toHaveTextContent('Indexing failed: search is unavailable.')
    await user.click(within(row).getByRole('button', { name: 'Retry' }))
    expect(await within(row).findByText('Indexing')).toBeInTheDocument()
  })

  it('uploads files with per-file results: accepted, duplicate, wrong type', async () => {
    const user = userEvent.setup({ applyAccept: false })
    server.use(
      http.post(`${API}/workspaces/:ws/documents`, async ({ request }) => {
        // jsdom's FormData can't be parsed by undici here; read the multipart text instead.
        const filename = /filename="([^"]+)"/.exec(await request.text())?.[1] ?? '?'
        if (filename === 'again.md') return problem(409, 'This file is already in the workspace.')
        return HttpResponse.json(document({ filename, status: 'ready' }), { status: 201 })
      }),
    )
    renderApp(`/w/${WS}/sources`)
    const input = await screen.findByLabelText('Choose files to upload')
    await user.upload(input, [
      new File(['# Notes'], 'notes.md', { type: 'text/markdown' }),
      new File(['# Notes'], 'again.md', { type: 'text/markdown' }),
      new File(['MZ'], 'tool.exe', { type: 'application/octet-stream' }),
    ])
    const rows = () => screen.getAllByTestId('upload-row')
    expect(await screen.findByText(/Uploaded\. Indexing continues below/)).toBeInTheDocument()
    expect(await screen.findByText('Already in this workspace (same content).')).toBeInTheDocument()
    expect(screen.getByText(/Not a supported type/)).toBeInTheDocument()
    expect(rows()).toHaveLength(3)
  })

  it('explains why a file from a repository cannot be deleted', async () => {
    const user = userEvent.setup()
    server.use(
      http.get(`${API}/workspaces/:ws/documents`, () =>
        HttpResponse.json([document({ source_id: 's1', source_path: 'docs/guide.md', filename: 'guide.md' })]),
      ),
    )
    renderApp(`/w/${WS}/sources`)
    const button = await screen.findByRole('button', { name: 'Delete guide.md' })
    expect(button).toBeDisabled()
    await user.hover(button.parentElement!)
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/follow the repository/)
  })
})
