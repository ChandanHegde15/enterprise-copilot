import { Monitor, Moon, Sun } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { Toaster } from 'sonner'

import { cn } from '../lib/cn'
import { setTheme, useTheme, type ThemeChoice } from '../lib/theme'

const OPTIONS: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: 'light', label: 'Light', icon: Sun },
  { value: 'dark', label: 'Dark', icon: Moon },
  { value: 'system', label: 'Match system', icon: Monitor },
]

/** A small menu: light, dark or match the system setting. */
export function ThemeToggle({ className }: { className?: string }) {
  const [choice, shown] = useTheme()
  const Icon = shown === 'dark' ? Moon : Sun
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          className={cn('rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800', className)}
          aria-label={`Theme: ${OPTIONS.find((o) => o.value === choice)?.label}. Change theme`}
          title="Theme"
        >
          <Icon className="size-4" />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={4}
          className="z-50 w-44 rounded-md border border-slate-200 bg-white p-1 shadow-lg"
        >
          <DropdownMenu.RadioGroup value={choice} onValueChange={(value) => setTheme(value as ThemeChoice)}>
            {OPTIONS.map(({ value, label, icon: OptionIcon }) => (
              <DropdownMenu.RadioItem
                key={value}
                value={value}
                className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm text-slate-700 outline-none data-[highlighted]:bg-slate-100 data-[state=checked]:font-medium data-[state=checked]:text-accent-700"
              >
                <OptionIcon className="size-4" aria-hidden />
                {label}
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}

/** Notifications in the current theme. */
export function ThemedToaster() {
  const [, shown] = useTheme()
  return <Toaster position="top-right" richColors closeButton theme={shown} />
}
