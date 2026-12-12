export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })
const absolute = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

/** "2 minutes ago", "yesterday", falling back to a date after a week. */
export function formatRelative(iso: string, now: number = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000)
  const abs = Math.abs(seconds)
  if (abs < 45) return 'just now'
  if (abs < 3600) return relative.format(Math.round(seconds / 60), 'minute')
  if (abs < 86400) return relative.format(Math.round(seconds / 3600), 'hour')
  if (abs < 7 * 86400) return relative.format(Math.round(seconds / 86400), 'day')
  return absolute.format(new Date(iso))
}

export function formatDateTime(iso: string): string {
  return absolute.format(new Date(iso))
}

export function plural(count: number, word: string, many = `${word}s`): string {
  return `${count} ${count === 1 ? word : many}`
}

/** "Today", "Yesterday", "Previous 7 days", "Previous 30 days" or the month and year. */
export function historyGroup(iso: string, now: Date = new Date()): string {
  const date = new Date(iso)
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const day = 86_400_000
  const t = date.getTime()
  if (t >= startOfToday) return 'Today'
  if (t >= startOfToday - day) return 'Yesterday'
  if (t >= startOfToday - 7 * day) return 'Previous 7 days'
  if (t >= startOfToday - 30 * day) return 'Previous 30 days'
  return date.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
}

/** When something is due: "in 3 hours", or "soon" once the time has passed. */
export function formatDue(iso: string, now: number = Date.now()): string {
  return new Date(iso).getTime() <= now ? 'soon' : formatRelative(iso, now)
}

/** The link for an invitation token: the token goes after #, so it never reaches a server log. */
export function inviteLink(token: string, origin: string = window.location.origin): string {
  return `${origin}/join#${token}`
}
