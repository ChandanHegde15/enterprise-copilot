import { screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'

import { API, problem } from '../test/handlers'
import { renderApp } from '../test/render'
import { server } from '../test/server'

describe('LoginPage', () => {
  it('explains a failed Google sign-in from the fixed reason code', async () => {
    server.use(
      http.get(`${API}/auth/me`, () => problem(401, 'Not signed in.')),
      http.get(`${API}/auth/providers`, () => HttpResponse.json({ google: true, dev_login: false })),
    )
    renderApp('/login?error=cancelled')
    expect(await screen.findByRole('alert')).toHaveTextContent('Google sign-in was cancelled')
    expect(await screen.findByRole('button', { name: 'Continue with Google' })).toBeInTheDocument()
  })

  it('never shows text from the URL, only known messages', async () => {
    server.use(http.get(`${API}/auth/me`, () => problem(401, 'Not signed in.')))
    renderApp('/login?error=Call%20555-0100%20for%20help')
    expect(await screen.findByRole('alert')).toHaveTextContent('Google sign-in did not complete')
    expect(screen.queryByText(/555-0100/)).not.toBeInTheDocument()
  })
})
