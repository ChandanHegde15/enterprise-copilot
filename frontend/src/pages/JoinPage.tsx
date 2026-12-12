import { UserPlus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'
import { toast } from 'sonner'

import { ApiError } from '../api/client'
import { useAcceptInvite, useInvitePreview, useMe } from '../api/hooks'
import { Logo } from '../components/Logo'
import { Button, ErrorNotice, Spinner } from '../components/ui'
import { formatRelative } from '../lib/format'

const KEY = 'ec.invite'

/**
 * The invitation token arrives after `#` (`/join#<token>`), which browsers never send to a
 * server. It is moved to sessionStorage at once and removed from the address bar, so it
 * survives the sign-in round trip without appearing in any URL or history entry.
 */
function takeTokenFromHash(): string | null {
  const fromHash = window.location.hash.replace(/^#/, '').trim()
  try {
    if (fromHash) {
      sessionStorage.setItem(KEY, fromHash)
      window.history.replaceState(null, '', window.location.pathname)
    }
    return sessionStorage.getItem(KEY)
  } catch {
    return fromHash || null
  }
}

function forgetToken() {
  try {
    sessionStorage.removeItem(KEY)
  } catch {
    // storage blocked: nothing to forget
  }
}

/** `/join#<token>`: join a workspace from an invitation link. */
export function JoinPage() {
  const [token] = useState(takeTokenFromHash)
  const me = useMe()
  const signedIn = Boolean(me.data)
  const preview = useInvitePreview(signedIn ? token : null)
  const accept = useAcceptInvite()
  const navigate = useNavigate()

  useEffect(() => {
    // A link that does not work will not start working: do not keep it around.
    if (preview.error instanceof ApiError && preview.error.status === 404) forgetToken()
  }, [preview.error])

  if (!token) {
    return (
      <Frame>
        <ErrorNotice message="This page needs an invitation link. Ask the workspace owner to send you one." />
        <HomeLink />
      </Frame>
    )
  }
  if (me.isPending) return <Centered />
  const signedOut = me.data === null || (me.error instanceof ApiError && me.error.status === 401)
  if (signedOut) return <Navigate to="/login?next=%2Fjoin" replace />

  const onJoin = () =>
    accept.mutate(token, {
      onSuccess: (result) => {
        forgetToken()
        toast.success(result.joined ? `You joined ${result.workspace_name}` : `You are already a member of ${result.workspace_name}`)
        navigate(`/w/${result.workspace_id}/chat`, { replace: true })
      },
    })

  return (
    <Frame>
      {preview.isPending ? (
        <Centered />
      ) : preview.isError ? (
        <>
          <ErrorNotice message={preview.error.message} />
          <HomeLink />
        </>
      ) : (
        <div className="space-y-4">
          <div>
            <p className="text-sm text-slate-600">
              {preview.data.invited_by ? `${preview.data.invited_by} invited you to` : 'You are invited to'}
            </p>
            <h1 className="mt-1 text-xl font-semibold tracking-tight text-slate-900">{preview.data.workspace_name}</h1>
          </div>
          <p className="text-sm text-slate-600">
            {preview.data.role === 'viewer'
              ? 'You join as a viewer: you can read its documents and ask questions.'
              : 'You join as a member: you can read its documents, upload your own and ask questions.'}{' '}
            Your conversations stay private to you. Signed in as <span className="font-medium text-slate-800">{me.data?.email}</span>.
          </p>
          {accept.isError && <ErrorNotice message={accept.error.message} />}
          <div className="flex flex-wrap items-center gap-3">
            {preview.data.already_member ? (
              <Button variant="primary" onClick={() => navigate(`/w/${preview.data.workspace_id}/chat`, { replace: true })}>
                You are already a member: open it
              </Button>
            ) : (
              <Button variant="primary" icon={<UserPlus className="size-4" />} onClick={onJoin} loading={accept.isPending}>
                Join workspace
              </Button>
            )}
            <span className="text-xs text-slate-500">Link expires {formatRelative(preview.data.expires_at)}</span>
          </div>
        </div>
      )}
    </Frame>
  )
}

function Frame({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-full flex-col">
      <header className="border-b border-slate-200 bg-white px-6 py-3">
        <Logo />
      </header>
      <main className="flex flex-1 items-start justify-center p-6 pt-20">
        <div className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-6 shadow-sm">{children}</div>
      </main>
    </div>
  )
}

function Centered() {
  return (
    <div className="flex h-full items-center justify-center p-6">
      <Spinner label="Loading" />
    </div>
  )
}

function HomeLink() {
  return (
    <Link to="/" className="mt-4 inline-block text-sm text-accent-700 underline">
      Go to your workspaces
    </Link>
  )
}
