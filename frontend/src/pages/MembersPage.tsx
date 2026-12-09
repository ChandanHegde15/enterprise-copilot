import { Crown, UserPlus, Users } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'

import { useAddMember, useMembers } from '../api/hooks'
import { Badge, Button, ErrorNotice, Field, Skeleton } from '../components/ui'
import { useWorkspace } from '../components/workspace'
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
