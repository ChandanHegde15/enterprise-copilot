import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { document, usage, workspace, WS } from '../test/fixtures'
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

  it('shows the owner their quota usage across workspaces', async () => {
    renderApp(`/w/${WS}/sources`)
    const storage = await screen.findByRole('progressbar', { name: 'Storage' })
    expect(storage).toHaveAttribute('aria-valuetext', '3.0 MB of 30.0 MB')
    expect(storage).toHaveAttribute('aria-valuenow', '10')
    expect(screen.getByRole('progressbar', { name: 'Passages' })).toHaveAttribute('aria-valuetext', '1,200 of 5,000')
    expect(screen.getByRole('progressbar', { name: 'Workspaces' })).toHaveAttribute('aria-valuetext', '1 of 3')
    expect(screen.getByText(/This hour: 4 of 30 questions, 2 of 20 uploads/)).toBeInTheDocument()
  })

  it('says when the quota is used and when the demo is full', async () => {
    server.use(
      http.get(`${API}/usage`, () =>
        HttpResponse.json(usage({ chunks: { used: 5_000, limit: 5_000 }, site_full: true })),
      ),
    )
    renderApp(`/w/${WS}/sources`)
    expect(await screen.findByText(/Your quota is used/)).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(/The demo is full/)
  })

  it('tells a member that their files use the owner\'s quota', async () => {
    server.use(
      http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role: 'member' }])),
    )
    renderApp(`/w/${WS}/sources`)
    expect(await screen.findByText(/count toward the workspace owner's storage quota/)).toBeInTheDocument()
    expect(screen.queryByRole('progressbar', { name: 'Storage' })).not.toBeInTheDocument()
  })

  it('explains why no more repositories can be added', async () => {
    const user = userEvent.setup()
    const source = (id: string, repository: string) => ({
      id,
      kind: 'github',
      repository,
      url: `https://github.com/${repository}`,
      ref: 'main',
      include_globs: ['**/*.md'],
      status: 'synced',
      error: null,
      last_commit_sha: 'a'.repeat(40),
      last_synced_at: '2026-12-09T10:00:00Z',
      file_count: 1,
      last_sync: null,
      created_by: 'u-owner',
      created_at: '2026-12-09T10:00:00Z',
    })
    server.use(
      http.get(`${API}/workspaces/:ws/sources`, () =>
        HttpResponse.json([source('s1', 'acme/one'), source('s2', 'acme/two')]),
      ),
    )
    renderApp(`/w/${WS}/sources`)
    await screen.findByText('acme/two')
    const button = await screen.findByRole('button', { name: 'Add GitHub repository' })
    expect(button).toBeDisabled()
    await user.hover(button.parentElement!)
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/up to 2 repositories/)
  })

  it('shows the quota message when an upload is refused', async () => {
    const user = userEvent.setup()
    server.use(
      http.post(`${API}/workspaces/:ws/documents`, () =>
        problem(413, 'Your uploaded files are limited to 30 MB across all your workspaces (29.8 MB used, this file 1.0 MB).'),
      ),
    )
    renderApp(`/w/${WS}/sources`)
    await user.upload(await screen.findByLabelText('Choose files to upload'), [
      new File(['# Notes'], 'notes.md', { type: 'text/markdown' }),
    ])
    expect(await screen.findByText(/limited to 30 MB across all your workspaces/)).toBeInTheDocument()
  })
})
