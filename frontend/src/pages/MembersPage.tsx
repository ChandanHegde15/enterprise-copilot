import { Cloud, Crown, UserPlus, Users } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'

import type { Workspace } from '../api/client'
import { useAddMember, useMembers, useUpdateWorkspace } from '../api/hooks'
import { Badge, Button, ErrorNotice, Field, Skeleton } from '../components/ui'
import { useWorkspace } from '../components/workspace'
import { cn } from '../lib/cn'
import { formatDateTime, formatRelative } from '../lib/format'

function AddMemberForm({ workspaceId }: { workspaceId: string }) {
  const add = useAddMember(workspaceId)
  const [email, setEmail] = useState('')

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    add.mutate(email.trim(), {
      onSuccess: (member) => {
        toast.success(`${member.name ?? member.email} can now use this workspace`)
        setEmail('')
      },
    })
  }

  return (
    <form onSubmit={onSubmit} className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <Field
          className="flex-1"
          label="Add a member by email"
          type="email"
          required
          placeholder="colleague@company.com"
          value={email}
          onChange={(e) => {
            setEmail(e.target.value)
            if (add.isError) add.reset()
          }}
          hint="They must have signed in to Enterprise Copilot once. Members can read, upload and ask; only you manage members."
          error={add.isError ? add.error.message : null}
        />
        <Button
          type="submit"
          variant="primary"
          className="sm:mt-6"
          icon={<UserPlus className="size-4" />}
          loading={add.isPending}
          disabled={!email.trim()}
        >
          Add member
        </Button>
      </div>
    </form>
  )
}

/** Owner setting: may members send this workspace's passages to a cloud model with their key? */
function CloudModelsSetting({ workspace, isOwner }: { workspace: Workspace; isOwner: boolean }) {
  const update = useUpdateWorkspace(workspace.id)
  const allowed = workspace.allow_cloud_models ?? false
  const toggle = () =>
    update.mutate(
      { allow_cloud_models: !allowed },
      {
        onSuccess: (saved) =>
          toast.success(saved.allow_cloud_models ? 'Members may now use their own cloud API keys' : 'Cloud models are now off for this workspace'),
        onError: (error) => toast.error(error.message),
      },
    )
  return (
    <section aria-labelledby="cloud-models" className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start gap-3">
        <Cloud className="mt-0.5 size-4 shrink-0 text-slate-400" aria-hidden />
        <div className="min-w-0 flex-1">
          <h2 id="cloud-models" className="text-sm font-semibold text-slate-900">
            Members may use their own cloud API keys
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-slate-600">
            Answers can be written by a model each member chooses. A local model keeps passages on their computer. With a cloud key (OpenAI, Groq, Gemini…), the passages found for each question are sent from their browser to that provider. Keys never reach this server.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={allowed}
          aria-labelledby="cloud-models"
          disabled={!isOwner || update.isPending}
          onClick={toggle}
          title={isOwner ? undefined : 'Only the workspace owner can change this'}
          className={cn(
            'relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-60',
            allowed ? 'bg-accent-600' : 'bg-slate-300',
          )}
        >
          <span
            className={cn(
              'inline-block size-4 rounded-full bg-[#ffffff] shadow transition-transform',
              allowed ? 'translate-x-4.5' : 'translate-x-0.5',
            )}
          />
        </button>
      </div>
      {!isOwner && <p className="mt-2 pl-7 text-xs text-slate-500">Only the workspace owner can change this.</p>}
    </section>
  )
}

export function MembersPage() {
  const { workspace, me, isOwner } = useWorkspace()
  const members = useMembers(workspace.id)
  const owner = members.data?.find((m) => m.role === 'owner')

  return (
    <div className="mx-auto max-w-3xl space-y-6 px-6 py-8">
      <header>
        <h1 className="text-xl font-semibold tracking-tight text-slate-900">Members</h1>
        <p className="mt-1 text-sm text-slate-600">
          Only members can see this workspace's documents and ask questions about them.
        </p>
      </header>

      {isOwner ? (
        <AddMemberForm workspaceId={workspace.id} />
      ) : (
        <p className="rounded-md border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600">
          Only the workspace owner{owner ? ` (${owner.name ?? owner.email})` : ''} can add members.
          Ask them to add your colleague.
        </p>
      )}

      <CloudModelsSetting workspace={workspace} isOwner={isOwner} />

      {members.isPending ? (
        <div className="space-y-2">
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
        </div>
      ) : members.isError ? (
        <ErrorNotice message={members.error.message} onRetry={() => void members.refetch()} />
      ) : (
        <section aria-labelledby="member-list" className="overflow-hidden rounded-lg border border-slate-200 bg-white">
          <h2 id="member-list" className="flex items-center gap-2 border-b border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-900">
            <Users className="size-4 text-slate-400" aria-hidden />
            {members.data.length} {members.data.length === 1 ? 'member' : 'members'}
          </h2>
          <ul className="divide-y divide-slate-100">
            {members.data.map((member) => (
              <li key={member.user_id} data-testid="member-row" className="flex items-center gap-3 px-4 py-3">
                <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-slate-100 text-sm font-semibold text-slate-600">
                  {(member.name ?? member.email).slice(0, 1).toUpperCase()}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-slate-900">
                    {member.name ?? member.email}
                    {member.user_id === me.id && <span className="ml-1.5 font-normal text-slate-500">(you)</span>}
                  </p>
                  {member.name && <p className="truncate text-xs text-slate-500">{member.email}</p>}
                </div>
                <span className="hidden text-xs text-slate-500 sm:block" title={formatDateTime(member.joined_at)}>
                  joined {formatRelative(member.joined_at)}
                </span>
                {member.role === 'owner' ? (
                  <Badge tone="info" icon={<Crown className="size-3" aria-hidden />}>
                    Owner
                  </Badge>
                ) : (
                  <Badge>Member</Badge>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
