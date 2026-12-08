import { useEffect } from 'react'
import { Navigate, Outlet, useLocation, useNavigate } from 'react-router'

import { ApiError } from '../api/client'
import { useMe } from '../api/hooks'
import { Button, Spinner } from '../components/ui'
import { takeNext, wasSignedOutOnPurpose } from './next'

/** Shows the page only to a signed-in user; otherwise goes to /login and comes back after. */
export function RequireAuth() {
  const me = useMe()
  const location = useLocation()
  const navigate = useNavigate()
  const signedIn = Boolean(me.data)

  // Back from Google: continue to the page the user originally asked for. `takeNext` clears
  // the stored path, so this acts once, not on every later navigation.
  const here = location.pathname + location.search
  useEffect(() => {
    if (!signedIn) return
    const next = takeNext()
    if (next && next !== here) navigate(next, { replace: true })
  }, [signedIn, here, navigate])

  if (me.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner label="Loading" />
      </div>
    )
  }
  const signedOut = me.data === null || (me.error instanceof ApiError && me.error.status === 401)
  if (signedOut) {
    const query = here === '/' || wasSignedOutOnPurpose() ? '' : `?next=${encodeURIComponent(here)}`
    return <Navigate to={`/login${query}`} replace />
  }
  if (me.isError) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
        <p className="text-sm text-slate-700">{me.error.message}</p>
        <Button onClick={() => void me.refetch()} loading={me.isFetching}>
          Try again
        </Button>
      </div>
    )
  }
  return <Outlet />
}
