import { AlertTriangle, Gauge } from 'lucide-react'

import type { Usage } from '../../api/client'
import { useUsage } from '../../api/hooks'
import { cn } from '../../lib/cn'
import { formatBytes } from '../../lib/format'

type Meter = Usage['chunks']

/** Share of a limit used, 0..1. */
function share(meter: Meter): number {
  return meter.limit > 0 ? Math.min(1, meter.used / meter.limit) : 0
}

function Bar({ label, meter, text }: { label: string; meter: Meter; text: string }) {
  const value = share(meter)
  const tone = value >= 1 ? 'bg-red-500' : value >= 0.8 ? 'bg-amber-500' : 'bg-accent-500'
  return (
    <div className="min-w-0 flex-1">
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium text-slate-700">{label}</span>
        <span className="tabular-nums text-slate-500">{text}</span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(value * 100)}
        aria-valuetext={text}
        className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200"
      >
        <div className={cn('h-full rounded-full', tone)} style={{ width: `${Math.max(2, value * 100)}%` }} />
      </div>
    </div>
  )
}

/**
 * The demo's fair-use limits on the Sources page. Quotas belong to the workspace owner, so an
 * owner sees their numbers; a member is told whose quota their files use.
 */
export function UsageBar({ isOwner }: { isOwner: boolean }) {
  const usage = useUsage()
  if (!usage.data) return null // optional information: never block the page on it
  const u = usage.data
  const nearLimit = share(u.storage_bytes) >= 1 || share(u.chunks) >= 1

  return (
    <section aria-label="Usage" className="space-y-2">
      {u.site_full && (
        <p
          role="status"
          className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          The demo is full: new uploads and repository syncs are paused for everyone. You can still
          search and ask about the documents already here.
        </p>
      )}
      {isOwner ? (
        <div className="rounded-lg border border-slate-200 bg-white px-4 py-3">
          <div className="flex flex-col gap-3 sm:flex-row sm:gap-6">
            <Bar
              label="Storage"
              meter={u.storage_bytes}
              text={`${formatBytes(u.storage_bytes.used)} of ${formatBytes(u.storage_bytes.limit)}`}
            />
            <Bar
              label="Passages"
              meter={u.chunks}
              text={`${u.chunks.used.toLocaleString()} of ${u.chunks.limit.toLocaleString()}`}
            />
            <Bar
              label="Workspaces"
              meter={u.workspaces}
              text={`${u.workspaces.used} of ${u.workspaces.limit}`}
            />
          </div>
          <p className="mt-2 flex items-center gap-1.5 text-xs text-slate-500">
            <Gauge className="size-3.5 shrink-0" aria-hidden />
            {nearLimit
              ? 'Your quota is used: delete documents or repositories you no longer need to add more.'
              : `Free demo limits across all your workspaces. This hour: ${u.questions_per_hour.used} of ${u.questions_per_hour.limit} questions, ${u.uploads_per_hour.used} of ${u.uploads_per_hour.limit} uploads.`}
          </p>
        </div>
      ) : (
        <p className="flex items-center gap-1.5 text-xs text-slate-500">
          <Gauge className="size-3.5 shrink-0" aria-hidden />
          Files and repositories you add here count toward the workspace owner's storage quota.
        </p>
      )}
    </section>
  )
}
