/** Remembers where the user wanted to go across the Google redirect round trip. */
const KEY = 'ec.next'

/** Only same-app paths: never an absolute URL (no open redirect). */
export function safeNext(value: string | null | undefined): string | null {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) {
    return null
  }
  if (value.startsWith('/login') || value.startsWith('/api/')) return null
  return value
}

export function rememberNext(path: string | null): void {
  const safe = safeNext(path)
  if (safe) sessionStorage.setItem(KEY, safe)
  else sessionStorage.removeItem(KEY)
}

export function takeNext(): string | null {
  const value = safeNext(sessionStorage.getItem(KEY))
  sessionStorage.removeItem(KEY)
  return value
}

const LAST_WORKSPACE = 'ec.lastWorkspace'

export function rememberWorkspace(id: string): void {
  localStorage.setItem(LAST_WORKSPACE, id)
}

export function lastWorkspace(): string | null {
  return localStorage.getItem(LAST_WORKSPACE)
}

let signedOutOnPurpose = false

/**
 * After "Sign out" the login page should not offer to return to the previous user's page
 * (unlike an expired session). Cleared at the next sign-in; reading it has no side effect.
 */
export function setSignedOutOnPurpose(value: boolean): void {
  signedOutOnPurpose = value
}

export function wasSignedOutOnPurpose(): boolean {
  return signedOutOnPurpose
}
