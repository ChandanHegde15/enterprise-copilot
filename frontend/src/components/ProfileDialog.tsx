import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'

import type { User } from '../api/client'
import { useUpdateProfile } from '../api/hooks'
import { Button, Dialog, Field } from './ui'

/** Edit your own name and organization. */
export function ProfileDialog({ me, open, onOpenChange }: { me: User; open: boolean; onOpenChange: (open: boolean) => void }) {
  const update = useUpdateProfile()
  const [name, setName] = useState(me.name ?? '')
  const [organization, setOrganization] = useState(me.organization ?? '')
  const [jobTitle, setJobTitle] = useState(me.job_title ?? '')

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    update.mutate(
      { name: name.trim(), organization: organization.trim(), job_title: jobTitle.trim() },
      {
        onSuccess: () => {
          toast.success('Profile saved')
          onOpenChange(false)
        },
      },
    )
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
        if (next) {
          setName(me.name ?? '')
          setOrganization(me.organization ?? '')
          setJobTitle(me.job_title ?? '')
          update.reset()
        }
      }}
      title="Your profile"
      description={`Signed in as ${me.email}. Members of your workspaces see your name and organization.`}
    >
      <form onSubmit={onSubmit} className="space-y-4">
        <Field label="Your name" required maxLength={200} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
        <Field
          label="Job title"
          maxLength={80}
          autoComplete="organization-title"
          placeholder="e.g. Team captain"
          value={jobTitle}
          onChange={(e) => setJobTitle(e.target.value)}
          hint="Shown next to your name. What you may do in a workspace depends on your role there, not on your title."
        />
        <Field
          label="Your organization"
          maxLength={120}
          autoComplete="organization"
          placeholder="e.g. Acme Corp"
          value={organization}
          onChange={(e) => setOrganization(e.target.value)}
          hint="Your company or team. New workspaces you create belong to it unless you choose another."
          error={update.isError ? update.error.message : null}
        />
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={() => onOpenChange(false)} disabled={update.isPending}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={update.isPending} disabled={!name.trim()}>
            Save profile
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
