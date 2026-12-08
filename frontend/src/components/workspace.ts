import { useOutletContext } from 'react-router'

import type { User, Workspace } from '../api/client'

export interface WorkspaceContext {
  workspace: Workspace
  me: User
  isOwner: boolean
}

/** The current workspace and user, for pages inside the app shell. */
export function useWorkspace(): WorkspaceContext {
  return useOutletContext<WorkspaceContext>()
}
