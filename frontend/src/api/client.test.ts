import { http, HttpResponse } from 'msw'
import { describe, expect, it, vi } from 'vitest'

import { API, problem } from '../test/handlers'
import { server } from '../test/server'
import { api, ApiError, describeProblem, onUnauthorized } from './client'

describe('describeProblem', () => {
  it('prefers the server detail', () => {
    expect(describeProblem(409, { detail: 'This file is already in the workspace.' })).toBe(
      'This file is already in the workspace.',
    )
  })

  it('names fields of validation errors', () => {
    const message = describeProblem(422, {
      detail: 'Request is invalid.',
      errors: [{ loc: ['body', 'repository'], msg: 'Value error, use owner/name', type: 'value_error' }],
    })
    expect(message).toBe('repository: use owner/name')
  })

  it('explains a network failure', () => {
    expect(describeProblem(0, {})).toMatch(/Cannot reach the server/)
  })

  it('explains a bare 429 or 413 (no detail, e.g. from a proxy)', () => {
    expect(describeProblem(429, { title: 'Too Many Requests' })).toMatch(/Wait a few minutes/)
    expect(describeProblem(413, {})).toMatch(/limits of this demo/)
  })
})

describe('api', () => {
  it('turns problem+json into an ApiError with the detail', async () => {
    server.use(http.get(`${API}/workspaces`, () => problem(404, 'Workspace not found.')))
    const error = await api('/workspaces').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(404)
    expect((error as ApiError).message).toBe('Workspace not found.')
  })

  it('reports a 401 so the app can show the login page, unless told not to', async () => {
    const handler = vi.fn()
    onUnauthorized(handler)
    server.use(http.get(`${API}/auth/me`, () => problem(401, 'Please sign in.')))
    await expect(api('/auth/me', { quiet401: true })).rejects.toThrow('Please sign in.')
    expect(handler).not.toHaveBeenCalled()
    await expect(api('/auth/me')).rejects.toThrow('Please sign in.')
    expect(handler).toHaveBeenCalledOnce()
  })

  it('handles a non-JSON error page', async () => {
    server.use(http.get(`${API}/workspaces`, () => new HttpResponse('Bad gateway', { status: 502 })))
    await expect(api('/workspaces')).rejects.toThrow(/502|Bad Gateway/i)
  })
})
