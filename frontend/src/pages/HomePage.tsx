import { FolderPlus } from 'lucide-react'
import { useState } from 'react'
import { Navigate } from 'react-router'

import { useLogout, useMe, useWorkspaces } from '../api/hooks'
import { lastWorkspace } from '../auth/next'
import { CreateWorkspaceForm } from '../components/CreateWorkspaceForm'
import { Logo } from '../components/Logo'
import { Button, ErrorNotice, Spinner } from '../components/ui'

/** `/`: open the last used workspace, or help the user create a first one. */
export function HomePage() {
  const workspaces = useWorkspaces()
  const me = useMe()
  const logout = useLogout()
  // Once the user creates a workspace here, the form opens it; don't redirect elsewhere.
  const [created, setCreated] = useState(false)

  if (workspaces.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner label="Loading workspaces" />
      </div>
    )
  }
  if (workspaces.isError) {
    return (
      <div className="mx-auto max-w-md p-6 pt-24">
        <ErrorNotice message={workspaces.error.message} onRetry={() => void workspaces.refetch()} />
      </div>
    )
  }
  const list = workspaces.data
  if (list.length > 0 && !created) {
    const remembered = list.find((w) => w.id === lastWorkspace())
    return <Navigate to={`/w/${(remembered ?? list[0]).id}`} replace />
  }

  return (
    <div className="flex min-h-full flex-col">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3">
        <Logo />
        <div className="flex items-center gap-3 text-sm text-slate-600">
          <span>{me.data?.email}</span>
          <Button size="sm" variant="ghost" onClick={() => logout.mutate()} loading={logout.isPending}>
            Sign out
          </Button>
        </div>
      </header>
      <main className="flex flex-1 items-start justify-center p-6 pt-20">
        <div className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
          <div className="mb-5 flex items-center gap-3">
            <div className="flex size-10 items-center justify-center rounded-full bg-accent-50 text-accent-600">
              <FolderPlus className="size-5" aria-hidden />
            </div>
            <div>
              <h1 className="font-semibold text-slate-900">Set up your account</h1>
              <p className="text-sm text-slate-600">
                Tell us who you are, then create your first workspace. Or ask a workspace owner to add{' '}
                {me.data?.email ?? 'you'}.
              </p>
            </div>
          </div>
          <CreateWorkspaceForm withProfile onDone={() => setCreated(true)} />
        </div>
      </main>
    </div>
  )
}
