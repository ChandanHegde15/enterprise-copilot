import { Check, Cloud, Copy, Crown, KeyRound, Link2, LogOut, Trash2, UserMinus, UserPlus, Users } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'

import type { InviteCreated, Member, Workspace } from '../api/client'
import {
  useAddMember,
  useChangeRole,
  useCreateInvite,
  useDeleteInvite,
  useDeleteWorkspace,
  useInvites,
  useMembers,
  useRemoveMember,
  useTransferOwnership,
  useUpdateWorkspace,
} from '../api/hooks'
import { Badge, Button, ConfirmDialog, Dialog, ErrorNotice, Field, Skeleton } from '../components/ui'
import { useWorkspace } from '../components/workspace'
import { cn } from '../lib/cn'
import { formatDateTime, formatRelative, inviteLink } from '../lib/format'
import { assignableRoles, mayManage, ROLE_HELP, ROLE_LABEL, type Role } from '../lib/roles'

const SELECT = 'rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-900'

function AddMemberForm({ workspaceId, myRole }: { workspaceId: string; myRole: Role }) {
  const add = useAddMember(workspaceId)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<Role>('member')

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    add.mutate({ email: email.trim(), role: role as 'admin' | 'member' | 'viewer' }, {
      onSuccess: (member) => {
        toast.success(`${member.name ?? member.email} joined as ${ROLE_LABEL[member.role].toLowerCase()}`)
        setEmail('')
      },
    })
  }

  return (
    <form onSubmit={onSubmit} className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <Field
          className="flex-1"
          label="Add someone by email"
          type="email"
          required
          placeholder="colleague@company.com"
          value={email}
          onChange={(e) => {
            setEmail(e.target.value)
            if (add.isError) add.reset()
          }}
          hint="They must have signed in to Enterprise Copilot once."
          error={add.isError ? add.error.message : null}
        />
        <label className="flex flex-col gap-1 text-sm font-medium text-slate-700">
          Role
          <select className={SELECT} value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {assignableRoles(myRole).map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </select>
        </label>
        <Button
          type="submit"
          variant="primary"
          className="sm:mt-6"
          icon={<UserPlus className="size-4" />}
          loading={add.isPending}
          disabled={!email.trim()}
        >
          Add
        </Button>
      </div>
    </form>
  )
}

const EXPIRY_CHOICES = [1, 7, 30]
const USE_CHOICES = [1, 10, 100]

/** Owner or admin: links anyone signed in can use to join, without being added by email first. */
function InviteLinks({ workspaceId }: { workspaceId: string }) {
  const invites = useInvites(workspaceId, true)
  const create = useCreateInvite(workspaceId)
  const remove = useDeleteInvite(workspaceId)
  const [days, setDays] = useState(7)
  const [uses, setUses] = useState(10)
  const [linkRole, setLinkRole] = useState<'member' | 'viewer'>('member')
  const [fresh, setFresh] = useState<InviteCreated | null>(null)
  const [copied, setCopied] = useState(false)

  const onCreate = () =>
    create.mutate(
      { expires_in_days: days, max_uses: uses, role: linkRole },
      {
        onSuccess: (created) => {
          setFresh(created)
          setCopied(false)
        },
        onError: (error) => toast.error(error.message),
      },
    )

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      toast.success('Invitation link copied')
    } catch {
      toast.error('Could not copy: select the link and copy it by hand')
    }
  }

  const select = SELECT
  return (
    <section aria-labelledby="invite-links" className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="flex items-start gap-3">
        <Link2 className="mt-0.5 size-4 shrink-0 text-slate-400" aria-hidden />
        <div className="min-w-0 flex-1 space-y-3">
          <div>
            <h2 id="invite-links" className="text-sm font-semibold text-slate-900">
              Invite with a link
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">
              Anyone who signs in with the link joins with the role you choose, even if they have never used Enterprise Copilot. Share it only
              with people you trust, and delete it when you no longer need it.
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-3 text-sm">
            <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
              Joins as
              <select className={select} value={linkRole} onChange={(e) => setLinkRole(e.target.value as 'member' | 'viewer')}>
                <option value="member">Member</option>
                <option value="viewer">Viewer</option>
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
              Expires after
              <select className={select} value={days} onChange={(e) => setDays(Number(e.target.value))}>
                {EXPIRY_CHOICES.map((d) => (
                  <option key={d} value={d}>
                    {d === 1 ? '1 day' : `${d} days`}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
              Can be used
              <select className={select} value={uses} onChange={(e) => setUses(Number(e.target.value))}>
                {USE_CHOICES.map((u) => (
                  <option key={u} value={u}>
                    {u === 1 ? 'once' : `${u} times`}
                  </option>
                ))}
              </select>
            </label>
            <Button variant="primary" icon={<Link2 className="size-4" />} onClick={onCreate} loading={create.isPending}>
              Create link
            </Button>
          </div>
          {fresh && (
            <div className="rounded-md border border-emerald-200 bg-emerald-50 p-3" data-testid="new-invite">
              <p className="text-xs font-medium text-emerald-900">Copy this link now: it is shown only once.</p>
              <div className="mt-2 flex items-center gap-2">
                <input
                  readOnly
                  aria-label="Invitation link"
                  value={inviteLink(fresh.token)}
                  onFocus={(e) => e.currentTarget.select()}
                  className="min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-2 py-1.5 font-mono text-xs text-slate-900"
                />
                <Button
                  size="sm"
                  icon={copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                  onClick={() => void copy(inviteLink(fresh.token))}
                >
                  {copied ? 'Copied' : 'Copy'}
                </Button>
              </div>
            </div>
          )}
          {invites.data && invites.data.length > 0 && (
            <ul className="divide-y divide-slate-100 rounded-md border border-slate-200" aria-label="Working invitation links">
              {invites.data.map((invite) => (
                <li key={invite.id} data-testid="invite-row" className="flex items-center gap-3 px-3 py-2 text-xs text-slate-600">
                  <span className="flex-1">
                    {ROLE_LABEL[invite.role]} link · created {formatRelative(invite.created_at)} · used {invite.use_count} of {invite.max_uses} · expires{' '}
                    <span title={formatDateTime(invite.expires_at)}>{formatRelative(invite.expires_at)}</span>
                  </span>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label="Delete this invitation link"
                    icon={<Trash2 className="size-3.5" />}
                    loading={remove.isPending && remove.variables === invite.id}
                    onClick={() =>
                      remove.mutate(invite.id, {
                        onSuccess: () => {
                          if (fresh?.id === invite.id) setFresh(null)
                          toast.success('Link deleted: it no longer works')
                        },
                        onError: (error) => toast.error(error.message),
                      })
                    }
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  )
}

/** Owner or admin: the workspace's own name and the organization it belongs to. */
function WorkspaceDetails({ workspace }: { workspace: Workspace }) {
  const update = useUpdateWorkspace(workspace.id)
  const [name, setName] = useState(workspace.name)
  const [organization, setOrganization] = useState(workspace.organization ?? '')
  const changed = name.trim() !== workspace.name || organization.trim() !== (workspace.organization ?? '')

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate(
      { name: name.trim(), organization: organization.trim() },
      { onSuccess: () => toast.success('Workspace details saved') },
    )
  }

  return (
    <form onSubmit={onSubmit} aria-labelledby="workspace-details" className="rounded-lg border border-slate-200 bg-white p-4">
      <h2 id="workspace-details" className="text-sm font-semibold text-slate-900">
        Workspace details
      </h2>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <Field label="Workspace name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
        <Field
          label="Organization"
          maxLength={120}
          placeholder="e.g. Acme Corp"
          value={organization}
          onChange={(e) => setOrganization(e.target.value)}
          error={update.isError ? update.error.message : null}
        />
      </div>
      <div className="mt-3 flex justify-end">
        <Button type="submit" variant="primary" size="sm" loading={update.isPending} disabled={!changed || !name.trim()}>
          Save details
        </Button>
      </div>
    </form>
  )
}

/** Owner: delete the workspace for everyone, after typing its name. */
function DeleteWorkspace({ workspace }: { workspace: Workspace }) {
  const remove = useDeleteWorkspace(workspace.id)
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const matches = typed.trim() === workspace.name

  const onDelete = (event: FormEvent) => {
    event.preventDefault()
    if (!matches) return
    remove.mutate(undefined, {
      onSuccess: () => {
        toast.success(`Deleted ${workspace.name}`)
        navigate('/', { replace: true })
      },
    })
  }

  return (
    <section aria-labelledby="danger-zone" className="rounded-lg border border-red-200 bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 id="danger-zone" className="text-sm font-semibold text-red-700">
            Delete this workspace
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-slate-600">
            Removes it for every member, with all its documents, repositories, conversations and invitation links. This cannot be
            undone.
          </p>
        </div>
        <Button variant="danger" icon={<Trash2 className="size-4" />} onClick={() => setOpen(true)}>
          Delete workspace
        </Button>
      </div>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next)
          if (!next) {
            setTyped('')
            remove.reset()
          }
        }}
        title={`Delete ${workspace.name}?`}
        description="Everything in it is deleted for every member. This cannot be undone."
      >
        <form onSubmit={onDelete} className="space-y-4">
          <Field
            label={`Type the workspace name (${workspace.name}) to confirm`}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            error={remove.isError ? remove.error.message : null}
          />
          <div className="flex justify-end gap-2">
            <Button type="button" onClick={() => setOpen(false)} disabled={remove.isPending}>
              Cancel
            </Button>
            <Button type="submit" variant="danger" disabled={!matches} loading={remove.isPending}>
              Delete forever
            </Button>
          </div>
        </form>
      </Dialog>
    </section>
  )
}

/** The role of one person: a picker for those allowed to change it, otherwise a badge. */
function MemberRole({ workspace, member, meId, myRole }: { workspace: Workspace; member: Member; meId: string; myRole: Role }) {
  const change = useChangeRole(workspace.id)
  const who = member.name ?? member.email
  if (member.user_id === meId || !mayManage(myRole, member.role)) {
    return member.role === 'owner' ? (
      <Badge tone="info" icon={<Crown className="size-3" aria-hidden />}>
        Owner
      </Badge>
    ) : (
      <Badge tone={member.role === 'admin' ? 'info' : 'neutral'}>{ROLE_LABEL[member.role]}</Badge>
    )
  }
  const choices = assignableRoles(myRole)
  return (
    <select
      aria-label={`Role of ${who}`}
      className={cn(SELECT, 'py-1 text-xs')}
      value={member.role}
      disabled={change.isPending}
      onChange={(e) => {
        const role = e.target.value as 'admin' | 'member' | 'viewer'
        change.mutate(
          { userId: member.user_id, role },
          {
            onSuccess: () => toast.success(`${who} is now ${ROLE_LABEL[role].toLowerCase()}`),
            onError: (error) => toast.error(error.message),
          },
        )
      }}
    >
      {(choices.includes(member.role) ? choices : [member.role, ...choices]).map((r) => (
        <option key={r} value={r}>
          {ROLE_LABEL[r]}
        </option>
      ))}
    </select>
  )
}

/** Owner: hand the workspace over to someone else (they become owner, you stay as an admin). */
function TransferAction({ workspace, member }: { workspace: Workspace; member: Member }) {
  const transfer = useTransferOwnership(workspace.id)
  const [confirming, setConfirming] = useState(false)
  const who = member.name ?? member.email
  return (
    <>
      <Button size="sm" variant="ghost" aria-label={`Make ${who} the owner`} title="Make owner" icon={<KeyRound className="size-3.5" />} onClick={() => setConfirming(true)} />
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Make ${who} the owner of ${workspace.name}?`}
        description="They get every right, including deleting the workspace, and it counts in their limits. You stay on as an admin. Only they can hand it back."
        confirmLabel="Make owner"
        onConfirm={() =>
          transfer.mutate(member.user_id, {
            onSuccess: () => {
              setConfirming(false)
              toast.success(`${who} now owns ${workspace.name}`)
            },
            onError: (error) => {
              setConfirming(false)
              toast.error(error.message)
            },
          })
        }
        pending={transfer.isPending}
      />
    </>
  )
}

/** Owner or admin: remove someone. Anyone but the owner: leave the workspace. */
function MemberAction({ workspace, member, meId, myRole }: { workspace: Workspace; member: Member; meId: string; myRole: Role }) {
  const remove = useRemoveMember(workspace.id, meId)
  const navigate = useNavigate()
  const [confirming, setConfirming] = useState(false)
  const self = member.user_id === meId
  if (member.role === 'owner' || (!self && !mayManage(myRole, member.role))) return null
  const who = member.name ?? member.email

  const onConfirm = () =>
    remove.mutate(member.user_id, {
      onSuccess: () => {
        setConfirming(false)
        if (self) {
          toast.success(`You left ${workspace.name}`)
          navigate('/', { replace: true })
        } else {
          toast.success(`${who} was removed`)
        }
      },
      onError: (error) => {
        setConfirming(false)
        toast.error(error.message)
      },
    })

  return (
    <>
      <Button
        size="sm"
        variant="ghost"
        aria-label={self ? 'Leave this workspace' : `Remove ${who}`}
        icon={self ? <LogOut className="size-3.5" /> : <UserMinus className="size-3.5" />}
        onClick={() => setConfirming(true)}
      >
        {self ? 'Leave' : null}
      </Button>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={self ? `Leave ${workspace.name}?` : `Remove ${who}?`}
        description={
          self
            ? 'You will lose access to its documents, and your conversations in it are deleted. The owner or an admin can invite you again.'
            : 'They lose access at once, and their conversations in this workspace are deleted. Documents they added stay.'
        }
        confirmLabel={self ? 'Leave workspace' : 'Remove member'}
        onConfirm={onConfirm}
        pending={remove.isPending}
      />
    </>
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
  const { workspace, me, isOwner, isAdmin } = useWorkspace()
  const myRole = workspace.role as Role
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

      {isAdmin && <WorkspaceDetails key={workspace.id + workspace.name + (workspace.organization ?? '')} workspace={workspace} />}

      {isAdmin ? (
        <>
          <AddMemberForm workspaceId={workspace.id} myRole={myRole} />
          <InviteLinks workspaceId={workspace.id} />
        </>
      ) : (
        <p className="rounded-md border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600">
          Only the owner{owner ? ` (${owner.name ?? owner.email})` : ''} or an admin can add people. You are
          a {ROLE_LABEL[myRole].toLowerCase()} here: {ROLE_HELP[myRole].charAt(0).toLowerCase() + ROLE_HELP[myRole].slice(1)}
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
            {members.data.length} {members.data.length === 1 ? 'person' : 'people'}
          </h2>
          <details className="border-b border-slate-200 px-4 py-2 text-xs text-slate-600">
            <summary className="cursor-pointer font-medium text-slate-700">What each role can do</summary>
            <dl className="mt-2 space-y-1">
              {(['owner', 'admin', 'member', 'viewer'] as const).map((r) => (
                <div key={r} className="flex gap-2">
                  <dt className="w-16 shrink-0 font-medium text-slate-800">{ROLE_LABEL[r]}</dt>
                  <dd>{ROLE_HELP[r]}</dd>
                </div>
              ))}
            </dl>
          </details>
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
                  <p className="truncate text-xs text-slate-500">
                    {[member.name ? member.email : null, member.job_title, member.organization].filter(Boolean).join(' · ')}
                  </p>
                </div>
                <span className="hidden text-xs text-slate-500 sm:block" title={formatDateTime(member.joined_at)}>
                  joined {formatRelative(member.joined_at)}
                </span>
                <MemberRole workspace={workspace} member={member} meId={me.id} myRole={myRole} />
                {isOwner && member.user_id !== me.id && <TransferAction workspace={workspace} member={member} />}
                <MemberAction workspace={workspace} member={member} meId={me.id} myRole={myRole} />
              </li>
            ))}
          </ul>
        </section>
      )}

      {isOwner && <DeleteWorkspace workspace={workspace} />}
    </div>
  )
}
