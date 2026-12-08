import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'

import { useCreateWorkspace } from '../api/hooks'
import { Button, Field } from './ui'

/** Name a new workspace; on success, open it. */
export function CreateWorkspaceForm({ onDone }: { onDone?: () => void }) {
  const create = useCreateWorkspace()
  const navigate = useNavigate()
  const [name, setName] = useState('')

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    create.mutate(name.trim(), {
      onSuccess: (workspace) => {
        toast.success(`Workspace “${workspace.name}” created`)
        onDone?.()
        navigate(`/w/${workspace.id}/sources`)
      },
    })
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <Field
        label="Workspace name"
        required
        maxLength={80}
        autoFocus
        placeholder="e.g. Engineering handbook"
        value={name}
        onChange={(e) => setName(e.target.value)}
        hint="Documents and answers stay inside the workspace. You become its owner."
        error={create.isError ? create.error.message : null}
      />
      <div className="flex justify-end">
        <Button type="submit" variant="primary" loading={create.isPending} disabled={!name.trim()}>
          Create workspace
        </Button>
      </div>
    </form>
  )
}
