import { Check, ChevronsUpDown, FileText, LogOut, MessagesSquare, Pencil, Plus, Users } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useEffect, useState } from 'react'
import { NavLink, Outlet, useNavigate, useParams } from 'react-router'

import type { Workspace } from '../api/client'
import { useLogout, useMe, useWorkspaces } from '../api/hooks'
import { rememberWorkspace } from '../auth/next'
import { cn } from '../lib/cn'
import { NotFoundPage } from '../pages/NotFoundPage'
import { CreateWorkspaceForm } from './CreateWorkspaceForm'
import { Logo } from './Logo'
import { ProfileDialog } from './ProfileDialog'
import { ThemeToggle } from './ThemeToggle'
import { Dialog, ErrorNotice, Skeleton } from './ui'
import type { WorkspaceContext } from './workspace'

const NAV = [
  { to: 'chat', label: 'Ask', icon: MessagesSquare },
  { to: 'sources', label: 'Sources & documents', icon: FileText },
  { to: 'members', label: 'Members', icon: Users },
]

function WorkspaceSwitcher({
  current,
  workspaces,
  onCreate,
}: {
  current: Workspace
  workspaces: Workspace[]
  onCreate: () => void
}) {
  const navigate = useNavigate()
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          className="flex w-full items-center gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-2 text-left shadow-sm hover:bg-slate-50"
          aria-label={`Workspace: ${current.name}. Switch workspace`}
        >
          <span className="flex size-6 shrink-0 items-center justify-center rounded bg-accent-100 text-xs font-semibold text-accent-700">
            {current.name.slice(0, 1).toUpperCase()}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium text-slate-900">{current.name}</span>
            <span className="block truncate text-xs text-slate-500">
              {current.organization ? `${current.organization} · ` : ''}
              <span className="capitalize">{current.role}</span>
            </span>
          </span>
          <ChevronsUpDown className="size-4 shrink-0 text-slate-400" aria-hidden />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          sideOffset={4}
          className="z-50 max-h-80 w-64 overflow-y-auto rounded-md border border-slate-200 bg-white p-1 shadow-lg"
        >
          <DropdownMenu.Label className="px-2 py-1.5 text-xs font-medium text-slate-500">
            Workspaces
          </DropdownMenu.Label>
          {workspaces.map((w) => (
            <DropdownMenu.Item
              key={w.id}
              onSelect={() => navigate(`/w/${w.id}`)}
              className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm outline-none data-[highlighted]:bg-slate-100"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate">{w.name}</span>
                {w.organization && <span className="block truncate text-xs text-slate-500">{w.organization}</span>}
              </span>
              {w.id === current.id && <Check className="size-4 text-accent-600" aria-label="current" />}
            </DropdownMenu.Item>
          ))}
          <DropdownMenu.Separator className="my-1 h-px bg-slate-200" />
          <DropdownMenu.Item
            onSelect={onCreate}
            className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm text-slate-700 outline-none data-[highlighted]:bg-slate-100"
          >
            <Plus className="size-4" aria-hidden />
            New workspace
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}

export function AppShell() {
  const { workspaceId } = useParams()
  const workspaces = useWorkspaces()
  const me = useMe()
  const logout = useLogout()
  const [creating, setCreating] = useState(false)
  const [editingProfile, setEditingProfile] = useState(false)

  const workspace = workspaces.data?.find((w) => w.id === workspaceId)
  useEffect(() => {
    if (workspace) rememberWorkspace(workspace.id)
  }, [workspace])

  if (workspaces.isPending || !me.data) {
    return (
      <div className="flex h-full">
        <div className="hidden w-64 space-y-3 border-r border-slate-200 bg-white p-4 md:block">
          <Skeleton className="h-7 w-40" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-8 w-full" />
        </div>
        <div className="flex-1 space-y-4 p-8">
          <Skeleton className="h-8 w-64" />
          <Skeleton className="h-40 w-full" />
        </div>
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
  if (!workspace) {
    return <NotFoundPage message="This workspace does not exist, or you are not a member of it." />
  }

  const context: WorkspaceContext = {
    workspace,
    me: me.data,
    isOwner: workspace.role === 'owner',
    isAdmin: workspace.role === 'owner' || workspace.role === 'admin',
    canContribute: workspace.role !== 'viewer',
  }

  const switcher = (
    <WorkspaceSwitcher
      current={workspace}
      workspaces={workspaces.data}
      onCreate={() => setCreating(true)}
    />
  )

  return (
    <div className="flex h-full flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col gap-4 border-b border-slate-200 bg-white p-4 md:w-64 md:border-r md:border-b-0">
        <div className="flex items-center justify-between">
          <Logo />
          <ThemeToggle />
        </div>
        {switcher}
        <nav aria-label="Workspace" className="flex gap-1 md:flex-col">
          {NAV.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                cn(
                  'flex items-center gap-2 rounded-md px-2.5 py-2 text-sm font-medium',
                  isActive ? 'bg-accent-50 text-accent-700' : 'text-slate-700 hover:bg-slate-100',
                )
              }
            >
              <Icon className="size-4" aria-hidden />
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-slate-200 pt-3 md:mt-auto">
          <div className="flex items-center gap-2">
            {me.data.avatar_url ? (
              <img src={me.data.avatar_url} alt="" className="size-7 rounded-full" referrerPolicy="no-referrer" />
            ) : (
              <span className="flex size-7 items-center justify-center rounded-full bg-slate-200 text-xs font-semibold text-slate-700">
                {(me.data.name ?? me.data.email).slice(0, 1).toUpperCase()}
              </span>
            )}
            <div className="min-w-0 flex-1">
              {me.data.name && <p className="truncate text-sm font-medium">{me.data.name}</p>}
              {me.data.organization && <p className="truncate text-xs text-slate-600">{me.data.organization}</p>}
              <p className="truncate text-xs text-slate-500">{me.data.email}</p>
            </div>
            <button
              type="button"
              onClick={() => setEditingProfile(true)}
              className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              aria-label="Edit your profile"
              title="Edit your profile"
            >
              <Pencil className="size-4" />
            </button>
            <button
              type="button"
              onClick={() => logout.mutate()}
              disabled={logout.isPending}
              className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              aria-label="Sign out"
              title="Sign out"
            >
              <LogOut className="size-4" />
            </button>
          </div>
        </div>
      </aside>

      <main className="min-w-0 flex-1 overflow-y-auto">
        <Outlet key={workspace.id} context={context} />
      </main>

      <ProfileDialog me={me.data} open={editingProfile} onOpenChange={setEditingProfile} />

      <Dialog open={creating} onOpenChange={setCreating} title="New workspace">
        <CreateWorkspaceForm onDone={() => setCreating(false)} />
      </Dialog>
    </div>
  )
}
