import { useOutletContext } from 'react-router'

import type { User, Workspace } from '../api/client'

export interface WorkspaceContext {
  workspace: Workspace
  me: User
  isOwner: boolean
  /** Owner or admin: manages people, invitation links and everyone's content. */
  isAdmin: boolean
  /** Everyone but viewers: may upload documents and add or sync repositories. */
  canContribute: boolean
}

export const VIEWER_REASON = 'Viewers can read and ask, but not add or change content.'

/** The current workspace and user, for pages inside the app shell. */
export function useWorkspace(): WorkspaceContext {
  return useOutletContext<WorkspaceContext>()
}
