import { http, HttpResponse } from 'msw'

import { members, me, usage, workspace } from './fixtures'

const API = '*/api/v1'

export function problem(status: number, detail: string) {
  return HttpResponse.json(
    { type: 'about:blank', title: 'Error', status, detail },
    { status, headers: { 'Content-Type': 'application/problem+json' } },
  )
}

/** A signed-in owner with one workspace and nothing in it. Tests override what they need. */
export const baseHandlers = [
  http.get(`${API}/auth/me`, () => HttpResponse.json(me)),
  http.get(`${API}/auth/providers`, () => HttpResponse.json({ google: false, dev_login: true })),
  http.get(`${API}/workspaces`, () => HttpResponse.json([workspace])),
  http.get(`${API}/usage`, () => HttpResponse.json(usage())),
  http.get(`${API}/workspaces/:ws/members`, () => HttpResponse.json(members)),
  http.get(`${API}/workspaces/:ws/documents`, () => HttpResponse.json([])),
  http.get(`${API}/workspaces/:ws/sources`, () => HttpResponse.json([])),
  http.get(`${API}/workspaces/:ws/conversations`, () => HttpResponse.json([])),
]

export { API }
