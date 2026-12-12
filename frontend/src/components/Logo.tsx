import { cn } from '../lib/cn'

export function Logo({ inverted = false }: { inverted?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg viewBox="0 0 32 32" className="size-7" aria-hidden>
        <rect width="32" height="32" rx="7" fill={inverted ? '#ffffff' : '#1e3a5f'} />
        <path
          d="M9 10h14M9 16h10M9 22h6"
          stroke={inverted ? '#1e3a5f' : '#ffffff'}
          strokeWidth="2.6"
          strokeLinecap="round"
        />
        <circle cx="23" cy="22" r="3" fill="#f5a524" />
      </svg>
      <span className={cn('font-semibold tracking-tight', inverted ? 'text-on-accent' : 'text-slate-900')}>
        Enterprise Copilot
      </span>
    </span>
  )
}
