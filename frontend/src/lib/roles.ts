import type { Member } from '../api/client'

export type Role = Member['role']

export const ROLE_LABEL: Record<Role, string> = {
  owner: 'Owner',
  admin: 'Admin',
  member: 'Member',
  viewer: 'Viewer',
}

/** What each role may do; the server enforces the same rules. */
export const ROLE_HELP: Record<Role, string> = {
  owner: 'Everything, including deleting the workspace and handing it over. One per workspace.',
  admin: 'Adds and removes members and viewers, makes invitation links, manages every document and repository.',
  member: 'Reads, asks, uploads documents and adds repositories (and manages what they added).',
  viewer: 'Reads and asks only.',
}

const RANK: Record<Role, number> = { viewer: 0, member: 1, admin: 2, owner: 3 }

export const isAdminRole = (role: Role) => RANK[role] >= RANK.admin

/** Roles `me` may give to someone (ownership moves only by handing the workspace over). */
export function assignableRoles(me: Role): Role[] {
  if (me === 'owner') return ['admin', 'member', 'viewer']
  if (me === 'admin') return ['member', 'viewer']
  return []
}

/** May `me` change the role of, or remove, someone whose role is `theirs`? */
export function mayManage(me: Role, theirs: Role): boolean {
  if (theirs === 'owner') return false
  if (me === 'owner') return true
  return me === 'admin' && RANK[theirs] < RANK.admin
}
