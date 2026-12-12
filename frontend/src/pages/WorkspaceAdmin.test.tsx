import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, describe, expect, it } from 'vitest'

import type { Invite, Source } from '../api/client'
import { NOW, workspace, WS } from '../test/fixtures'
import { API, problem } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

const TOKEN = 'tok_abcdefghijklmnopqrstuvwxyz0123456789ABCDEF'

afterEach(() => {
  window.history.replaceState(null, '', '/')
  sessionStorage.clear()
})

describe('invitation links', () => {
  it('lets the owner create a link, shows it once, and delete it', async () => {
    const user = userEvent.setup()
    let invites: Invite[] = []
    let sent: unknown = null
    server.use(
      http.get(`${API}/workspaces/:ws/invites`, () => HttpResponse.json(invites)),
      http.post(`${API}/workspaces/:ws/invites`, async ({ request }) => {
        sent = await request.json()
        const created = { id: 'inv-1', role: 'member' as const, max_uses: 1, use_count: 0, expires_at: '2026-12-16T10:00:00Z', created_at: NOW, created_by: 'u-owner' }
        invites = [created]
        return HttpResponse.json({ ...created, token: TOKEN }, { status: 201 })
      }),
      http.delete(`${API}/workspaces/:ws/invites/:id`, () => {
        invites = []
        return new HttpResponse(null, { status: 204 })
      }),
    )
    renderApp(`/w/${WS}/members`)
    await user.selectOptions(await screen.findByLabelText('Can be used'), '1')
    await user.click(screen.getByRole('button', { name: 'Create link' }))

    const link = await screen.findByLabelText('Invitation link')
    expect(link).toHaveValue(`${window.location.origin}/join#${TOKEN}`)
    expect(sent).toEqual({ expires_in_days: 7, max_uses: 1, role: 'member' })
    expect(await screen.findByText(/used 0 of 1/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Delete this invitation link' }))
    await waitFor(() => expect(screen.queryByTestId('invite-row')).not.toBeInTheDocument())
    expect(screen.queryByLabelText('Invitation link')).not.toBeInTheDocument()
  })

  it('joins from /join#token: the token leaves the address bar and travels only in the body', async () => {
    const user = userEvent.setup()
    const bodies: unknown[] = []
    const urls: string[] = []
    let joined = false
    server.use(
      http.post(`${API}/invites/preview`, async ({ request }) => {
        urls.push(request.url)
        bodies.push(await request.json())
        return HttpResponse.json({ workspace_id: WS, workspace_name: 'Acme handbook', invited_by: 'Olivia Owner', already_member: false, expires_at: '2026-12-16T10:00:00Z' })
      }),
      http.post(`${API}/invites/accept`, async ({ request }) => {
        urls.push(request.url)
        bodies.push(await request.json())
        joined = true
        return HttpResponse.json({ workspace_id: WS, workspace_name: 'Acme handbook', joined: true })
      }),
      http.get(`${API}/workspaces`, () => HttpResponse.json(joined ? [{ ...workspace, role: 'member' }] : [])),
    )
    window.history.replaceState(null, '', `/join#${TOKEN}`)
    const { router } = renderApp('/join')

    expect(await screen.findByText('Olivia Owner invited you to')).toBeInTheDocument()
    expect(window.location.hash).toBe('')
    await user.click(screen.getByRole('button', { name: 'Join workspace' }))
    await waitFor(() => expect(router.state.location.pathname).toBe(`/w/${WS}/chat`))
    expect(bodies).toEqual([{ token: TOKEN }, { token: TOKEN }])
    expect(urls.some((u) => u.includes(TOKEN))).toBe(false)
    expect(sessionStorage.getItem('ec.invite')).toBeNull()
  })

  it('explains a link that no longer works', async () => {
    server.use(
      http.post(`${API}/invites/preview`, () =>
        problem(404, 'This invitation link does not work: it has expired, been used up or been turned off. Ask the workspace owner for a new one.'),
      ),
    )
    window.history.replaceState(null, '', `/join#${TOKEN}`)
    renderApp('/join')
    expect(await screen.findByText(/has expired, been used up/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to your workspaces' })).toBeInTheDocument()
    await waitFor(() => expect(sessionStorage.getItem('ec.invite')).toBeNull())
  })
})

describe('members and deleting', () => {
  it('lets the owner remove a member', async () => {
    const user = userEvent.setup()
    let removed = ''
    server.use(
      http.get(`${API}/workspaces/:ws/invites`, () => HttpResponse.json([])),
      http.delete(`${API}/workspaces/:ws/members/:user`, ({ params }) => {
        removed = String(params.user)
        return new HttpResponse(null, { status: 204 })
      }),
    )
    renderApp(`/w/${WS}/members`)
    await user.click(await screen.findByRole('button', { name: 'Remove member@example.com' }))
    await user.click(screen.getByRole('button', { name: 'Remove member' }))
    await waitFor(() => expect(screen.getAllByTestId('member-row')).toHaveLength(1))
    expect(removed).toBe('u-member')
  })

  it('lets a member leave and takes them home', async () => {
    const user = userEvent.setup()
    let left = false
    server.use(
      http.get(`${API}/workspaces`, () => HttpResponse.json(left ? [] : [{ ...workspace, role: 'member' }])),
      http.get(`${API}/workspaces/:ws/members`, () =>
        HttpResponse.json([
          { user_id: 'u-boss', email: 'boss@example.com', name: 'Boss', role: 'owner', joined_at: NOW },
          { user_id: 'u-owner', email: 'owner@example.com', name: 'Olivia Owner', role: 'member', joined_at: NOW },
        ]),
      ),
      http.delete(`${API}/workspaces/:ws/members/:user`, () => {
        left = true
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { router } = renderApp(`/w/${WS}/members`)
    expect(screen.queryByRole('button', { name: 'Delete workspace' })).not.toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Leave this workspace' }))
    await user.click(screen.getByRole('button', { name: 'Leave workspace' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
  })

  it('deletes the workspace only after its name is typed', async () => {
    const user = userEvent.setup()
    let deleted = false
    server.use(
      http.get(`${API}/workspaces/:ws/invites`, () => HttpResponse.json([])),
      http.get(`${API}/workspaces`, () => HttpResponse.json(deleted ? [] : [workspace])),
      http.delete(`${API}/workspaces/:ws`, () => {
        deleted = true
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { router } = renderApp(`/w/${WS}/members`)
    await user.click(await screen.findByRole('button', { name: 'Delete workspace' }))
    const confirm = screen.getByRole('button', { name: 'Delete forever' })
    expect(confirm).toBeDisabled()
    await user.type(screen.getByLabelText(/Type the workspace name/), 'Acme')
    expect(confirm).toBeDisabled()
    await user.type(screen.getByLabelText(/Type the workspace name/), ' handbook')
    await user.click(confirm)
    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
    expect(deleted).toBe(true)
  })
})

describe('automatic sync', () => {
  it('lets the manager switch automatic sync on', async () => {
    const user = userEvent.setup()
    const source: Source = {
      id: 'src-1', kind: 'github', repository: 'acme/handbook', url: 'https://github.com/acme/handbook', ref: 'main',
      include_globs: ['docs/**/*.md'], status: 'synced', error: null, last_commit_sha: 'abcdef1234567', last_synced_at: NOW,
      file_count: 3, last_sync: null, created_by: 'u-owner', created_at: NOW, auto_sync: false, next_auto_sync_at: null,
    }
    let sent: unknown = null
    server.use(
      http.get(`${API}/workspaces/:ws/sources`, () => HttpResponse.json([source])),
      http.patch(`${API}/workspaces/:ws/sources/:id`, async ({ request }) => {
        sent = await request.json()
        return HttpResponse.json({ ...source, auto_sync: true, next_auto_sync_at: '2099-01-01T00:00:00Z' })
      }),
    )
    renderApp(`/w/${WS}/sources`)
    const toggle = await screen.findByRole('switch', { name: 'Sync acme/handbook automatically' })
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    await user.click(toggle)
    await waitFor(() => expect(toggle).toHaveAttribute('aria-checked', 'true'))
    expect(sent).toEqual({ auto_sync: true })
    expect(screen.getByText(/next/)).toBeInTheDocument()
  })
})
