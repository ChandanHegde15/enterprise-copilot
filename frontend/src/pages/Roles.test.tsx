import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import type { Member } from '../api/client'
import { me, members, NOW, workspace, WS } from '../test/fixtures'
import { API } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

const admin: Member = { user_id: 'u-admin', email: 'admin@example.com', name: 'Ada Admin', role: 'admin', joined_at: NOW }
const viewer: Member = {
  user_id: 'u-viewer',
  email: 'viewer@example.com',
  name: 'Vic Viewer',
  role: 'viewer',
  joined_at: NOW,
  job_title: 'Intern',
}

function asRole(role: Member['role'], userId = me.id) {
  server.use(
    http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role }])),
    http.get(`${API}/auth/me`, () => HttpResponse.json({ ...me, id: userId })),
    http.get(`${API}/workspaces/:ws/members`, () => HttpResponse.json([...members, admin, viewer])),
    http.get(`${API}/workspaces/:ws/invites`, () => HttpResponse.json([])),
  )
}

describe('roles', () => {
  it('lets the owner change roles and hand the workspace over', async () => {
    const user = userEvent.setup()
    asRole('owner')
    const sent: unknown[] = []
    server.use(
      http.patch(`${API}/workspaces/:ws/members/:user`, async ({ request, params }) => {
        const body = (await request.json()) as { role: Member['role'] }
        sent.push({ user: params.user, ...body })
        return HttpResponse.json({ ...members[1], role: body.role })
      }),
      http.post(`${API}/workspaces/:ws/transfer`, async ({ request }) => {
        sent.push(await request.json())
        return HttpResponse.json([{ ...members[0], role: 'admin' }, { ...members[1], role: 'owner' }, admin, viewer])
      }),
    )
    renderApp(`/w/${WS}/members`)
    const role = await screen.findByRole('combobox', { name: 'Role of member@example.com' })
    expect(within(role).getAllByRole('option').map((o) => o.textContent)).toEqual(['Admin', 'Member', 'Viewer'])
    await user.selectOptions(role, 'viewer')
    await waitFor(() => expect(sent).toEqual([{ user: 'u-member', role: 'viewer' }]))
    expect(screen.getByText(/Ada Admin/)).toBeInTheDocument()
    expect(screen.getByText(/viewer@example.com · Intern/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Make member@example.com the owner' }))
    await user.click(screen.getByRole('button', { name: 'Make owner' }))
    await waitFor(() => expect(sent[1]).toEqual({ user_id: 'u-member' }))
  })

  it('lets an admin manage members and viewers but not admins or the workspace itself', async () => {
    const user = userEvent.setup()
    asRole('admin', admin.user_id)
    let added: unknown = null
    server.use(
      http.post(`${API}/workspaces/:ws/members`, async ({ request }) => {
        added = await request.json()
        return HttpResponse.json({ user_id: 'u-new', email: 'new@example.com', name: null, role: 'viewer', joined_at: NOW }, { status: 201 })
      }),
    )
    renderApp(`/w/${WS}/members`)
    // Members and viewers get a role picker without "Admin"; the owner and admins do not.
    const memberRole = await screen.findByRole('combobox', { name: 'Role of member@example.com' })
    expect(within(memberRole).getAllByRole('option').map((o) => o.textContent)).toEqual(['Member', 'Viewer'])
    expect(screen.queryByRole('combobox', { name: 'Role of Olivia Owner' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /the owner$/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove Olivia Owner' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove Vic Viewer' })).toBeInTheDocument()
    expect(screen.getByRole('form', { name: 'Workspace details' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete workspace' })).not.toBeInTheDocument()

    const roleField = screen.getByRole('combobox', { name: 'Role' })
    expect(within(roleField).getAllByRole('option').map((o) => o.textContent)).toEqual(['Member', 'Viewer'])
    await user.type(screen.getByLabelText('Add someone by email'), 'new@example.com')
    await user.selectOptions(roleField, 'viewer')
    await user.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(added).toEqual({ email: 'new@example.com', role: 'viewer' }))
  })

  it('creates viewer invitation links', async () => {
    const user = userEvent.setup()
    asRole('owner')
    let sent: unknown = null
    server.use(
      http.post(`${API}/workspaces/:ws/invites`, async ({ request }) => {
        sent = await request.json()
        return HttpResponse.json(
          { id: 'inv', role: 'viewer', max_uses: 10, use_count: 0, expires_at: NOW, created_at: NOW, created_by: me.id, token: 't'.repeat(43) },
          { status: 201 },
        )
      }),
    )
    renderApp(`/w/${WS}/members`)
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Joins as' }), 'viewer')
    await user.click(screen.getByRole('button', { name: 'Create link' }))
    await waitFor(() => expect(sent).toEqual({ expires_in_days: 7, max_uses: 10, role: 'viewer' }))
  })

  it('shows a viewer that they can read and ask, without upload or repository buttons that work', async () => {
    asRole('viewer', viewer.user_id)
    renderApp(`/w/${WS}/sources`)
    expect(await screen.findByText(/You are a viewer here/)).toBeInTheDocument()
    expect(screen.queryByTestId('dropzone')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add GitHub repository' })).toBeDisabled()
  })
})
