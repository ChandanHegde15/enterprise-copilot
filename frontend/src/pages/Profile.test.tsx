import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { me, members, NOW, workspace, WS } from '../test/fixtures'
import { API } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

describe('profile, organization and workspace names', () => {
  it('first sign-in asks for the name, the organization and a separate workspace name', async () => {
    const user = userEvent.setup()
    const sent: { path: string; body: unknown }[] = []
    let created = false
    server.use(
      http.get(`${API}/auth/me`, () => HttpResponse.json({ ...me, name: null, organization: null })),
      http.get(`${API}/workspaces`, () =>
        HttpResponse.json(created ? [{ ...workspace, name: 'HR policies', organization: 'Acme Corp' }] : []),
      ),
      http.patch(`${API}/auth/me`, async ({ request }) => {
        const body = (await request.json()) as Record<string, string>
        sent.push({ path: 'me', body })
        return HttpResponse.json({ ...me, ...body })
      }),
      http.post(`${API}/workspaces`, async ({ request }) => {
        const body = (await request.json()) as Record<string, string>
        sent.push({ path: 'workspaces', body })
        created = true
        return HttpResponse.json({ ...workspace, ...body }, { status: 201 })
      }),
    )
    const { router } = renderApp('/')
    expect(await screen.findByRole('heading', { name: 'Set up your account' })).toBeInTheDocument()
    const submit = screen.getByRole('button', { name: 'Create workspace' })
    await user.type(screen.getByLabelText('Workspace name'), 'HR policies')
    expect(submit).toBeDisabled() // the person's name is still missing
    await user.type(screen.getByLabelText('Your name'), 'Asha Rao')
    await user.type(screen.getByLabelText('Your organization'), 'Acme Corp')
    await user.click(submit)

    await waitFor(() => expect(router.state.location.pathname).toBe(`/w/${WS}/sources`))
    expect(sent).toEqual([
      { path: 'me', body: { name: 'Asha Rao', organization: 'Acme Corp' } },
      { path: 'workspaces', body: { name: 'HR policies', organization: 'Acme Corp' } },
    ])
  })

  it('shows the organization under the workspace and lets the person edit their profile', async () => {
    const user = userEvent.setup()
    let sent: unknown = null
    server.use(
      http.get(`${API}/workspaces`, () => HttpResponse.json([{ ...workspace, organization: 'Acme Corp' }])),
      http.patch(`${API}/auth/me`, async ({ request }) => {
        sent = await request.json()
        return HttpResponse.json({ ...me, name: 'Olivia O.', organization: 'Initech' })
      }),
    )
    renderApp(`/w/${WS}/members`)
    const switcher = await screen.findByRole('button', { name: /Workspace: Acme handbook/ })
    expect(within(switcher).getByText(/Acme Corp/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Edit your profile' }))
    const name = screen.getByLabelText('Your name')
    await user.clear(name)
    await user.type(name, 'Olivia O.')
    await user.type(screen.getByLabelText('Your organization'), 'Initech')
    await user.click(screen.getByRole('button', { name: 'Save profile' }))
    await waitFor(() => expect(sent).toEqual({ name: 'Olivia O.', organization: 'Initech', job_title: '' }))
    expect(await screen.findByText('Initech')).toBeInTheDocument()
  })

  it("lets the owner rename the workspace and set its organization, and shows members' organizations", async () => {
    const user = userEvent.setup()
    let sent: unknown = null
    server.use(
      http.get(`${API}/workspaces/:ws/invites`, () => HttpResponse.json([])),
      http.get(`${API}/workspaces/:ws/members`, () =>
        HttpResponse.json([members[0], { ...members[1], name: 'Mo Member', organization: 'Globex', joined_at: NOW }]),
      ),
      http.patch(`${API}/workspaces/:ws`, async ({ request }) => {
        sent = await request.json()
        return HttpResponse.json({ ...workspace, name: 'Onboarding', organization: 'Acme Corp' })
      }),
    )
    renderApp(`/w/${WS}/members`)
    expect(await screen.findByText(/member@example.com · Globex/)).toBeInTheDocument()
    const details = screen.getByRole('form', { name: 'Workspace details' })
    const name = within(details).getByLabelText('Workspace name')
    await user.clear(name)
    await user.type(name, 'Onboarding')
    await user.type(within(details).getByLabelText('Organization'), 'Acme Corp')
    await user.click(within(details).getByRole('button', { name: 'Save details' }))
    await waitFor(() => expect(sent).toEqual({ name: 'Onboarding', organization: 'Acme Corp' }))
  })
})
