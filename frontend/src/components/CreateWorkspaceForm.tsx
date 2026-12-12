import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'

import { useCreateWorkspace, useMe, useUpdateProfile } from '../api/hooks'
import { Button, Field } from './ui'

/**
 * Name a new workspace; on success, open it.
 *
 * A person, their organization and a workspace are three different things: "Asha Rao" works at
 * "Acme Corp" and keeps the "HR policies" documents in one workspace. With `withProfile` (the
 * first sign-in) the form also asks for the person's name and organization.
 */
export function CreateWorkspaceForm({ onDone, withProfile = false }: { onDone?: () => void; withProfile?: boolean }) {
  const me = useMe()
  const create = useCreateWorkspace()
  const profile = useUpdateProfile()
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [fullName, setFullName] = useState(me.data?.name ?? '')
  const [organization, setOrganization] = useState(me.data?.organization ?? '')

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault()
    const org = organization.trim()
    if (withProfile && (fullName.trim() !== (me.data?.name ?? '') || org !== (me.data?.organization ?? ''))) {
      try {
        await profile.mutateAsync({ name: fullName.trim(), organization: org })
      } catch {
        return // shown under the form
      }
    }
    create.mutate(
      { name: name.trim(), organization: org },
      {
        onSuccess: (workspace) => {
          toast.success(`Workspace “${workspace.name}” created`)
          onDone?.()
          navigate(`/w/${workspace.id}/sources`)
        },
      },
    )
  }

  const error = create.isError ? create.error.message : profile.isError ? profile.error.message : null
  return (
    <form onSubmit={(e) => void onSubmit(e)} className="space-y-4">
      {withProfile && (
        <Field
          label="Your name"
          required
          maxLength={200}
          autoComplete="name"
          placeholder="e.g. Asha Rao"
          value={fullName}
          onChange={(e) => setFullName(e.target.value)}
          hint="Shown to the members of your workspaces."
        />
      )}
      <Field
        label={withProfile ? 'Your organization' : 'Organization'}
        maxLength={120}
        autoComplete="organization"
        placeholder="e.g. Acme Corp"
        value={organization}
        onChange={(e) => setOrganization(e.target.value)}
        hint={withProfile ? 'Your company or team. Optional.' : 'The organization this workspace belongs to. Optional.'}
      />
      <Field
        label="Workspace name"
        required
        maxLength={80}
        autoFocus={!withProfile}
        placeholder="e.g. HR policies"
        value={name}
        onChange={(e) => setName(e.target.value)}
        hint="One collection of documents, such as a team, project or topic (not your organization's name). You become its owner."
        error={error}
      />
      <div className="flex justify-end">
        <Button
          type="submit"
          variant="primary"
          loading={create.isPending || profile.isPending}
          disabled={!name.trim() || (withProfile && !fullName.trim())}
        >
          Create workspace
        </Button>
      </div>
    </form>
  )
}
