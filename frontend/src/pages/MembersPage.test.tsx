import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { members, NOW, workspace, WS } from '../test/fixtures'
import { API, problem } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

describe('MembersPage', () => {
  it('lets the owner add a member and shows server errors', async () => {
    const user = userEvent.setup()
    server.use(
      http.post(`${API}/workspaces/:ws/members`, async ({ request }) => {
        const { email } = (await request.json()) as { email: string }
        if (email === 'nobody@example.com') {
          return problem(404, 'No user with this email has signed in yet. Ask them to sign in once.')
        }
        return HttpResponse.json({ user_id: 'u-new', email, name: null, role: 'member', joined_at: NOW }, { status: 201 })
      }),
    )
    renderApp(`/w/${WS}/members`)
    expect(await screen.findAllByTestId('member-row')).toHaveLength(2)

    const field = screen.getByLabelText('Add a member by email')
    await user.type(field, 'nobody@example.com')
    await user.click(screen.getByRole('button', { name: 'Add member' }))
    expect(await screen.findByText(/has signed in yet/)).toBeInTheDocument()

    await user.clear(field)
    await user.type(field, 'new@example.com')
    await user.click(screen.getByRole('button', { name: 'Add member' }))
    expect(await screen.findByText('new@example.com')).toBeInTheDocument()
    expect(screen.getAllByTestId('member-row')).toHaveLength(3)
  })

  it('tells a member who can add people, without a dead button', async () => {
    server.use(http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role: 'member' }])))
    renderApp(`/w/${WS}/members`)
    expect(await screen.findByText(/Only the workspace owner \(Olivia Owner\) can add members/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add member' })).not.toBeInTheDocument()
    expect(members).toHaveLength(2)
  })

  it("lets the owner allow members' own cloud API keys", async () => {
    const user = userEvent.setup()
    let sent: unknown = null
    let allowed = false
    server.use(
      http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, allow_cloud_models: allowed }])),
      http.patch(`${API}/workspaces/:ws`, async ({ request }) => {
        sent = await request.json()
        allowed = true
        return HttpResponse.json({ ...workspace, allow_cloud_models: true })
      }),
    )
    renderApp(`/w/${WS}/members`)
    const toggle = await screen.findByRole('switch', { name: /own cloud API keys/ })
    expect(toggle).toHaveAttribute('aria-checked', 'false')

    await user.click(toggle)

    expect(await screen.findByText('Members may now use their own cloud API keys')).toBeInTheDocument()
    expect(sent).toEqual({ allow_cloud_models: true })
    expect(await screen.findByRole('switch', { name: /own cloud API keys/ })).toHaveAttribute('aria-checked', 'true')
  })

  it('shows the cloud setting to members without letting them change it', async () => {
    server.use(http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role: 'member' }])))
    renderApp(`/w/${WS}/members`)
    expect(await screen.findByRole('switch', { name: /own cloud API keys/ })).toBeDisabled()
  })
})
