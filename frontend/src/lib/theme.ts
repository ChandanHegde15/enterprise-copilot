/**
 * Light, dark or "match the system" theme, remembered on this device.
 *
 * The `dark` class on <html> switches the colour variables in `index.css`; a small inline
 * script in `index.html` applies it before the first paint (no white flash in dark mode).
 */
import { useSyncExternalStore } from 'react'

export type ThemeChoice = 'light' | 'dark' | 'system'

const KEY = 'ec-theme'

function stored(): ThemeChoice {
  try {
    const value = window.localStorage.getItem(KEY)
    return value === 'light' || value === 'dark' ? value : 'system'
  } catch {
    return 'system'
  }
}

const media = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null

let choice: ThemeChoice = typeof window === 'undefined' ? 'system' : stored()
const listeners = new Set<() => void>()

export function resolvedTheme(value: ThemeChoice = choice): 'light' | 'dark' {
  if (value === 'system') return media?.matches ? 'dark' : 'light'
  return value
}

function apply(): void {
  if (typeof document === 'undefined') return
  const dark = resolvedTheme() === 'dark'
  document.documentElement.classList.toggle('dark', dark)
  document.documentElement.style.colorScheme = dark ? 'dark' : 'light'
  for (const listener of listeners) listener()
}

media?.addEventListener?.('change', () => {
  if (choice === 'system') apply()
})

export function setTheme(next: ThemeChoice): void {
  choice = next
  try {
    if (next === 'system') window.localStorage.removeItem(KEY)
    else window.localStorage.setItem(KEY, next)
  } catch {
    // storage blocked: the choice lasts for this page only
  }
  apply()
}

export function initTheme(): void {
  apply()
}

/** `[choice, resolved]`: what the user picked and what is shown. */
export function useTheme(): [ThemeChoice, 'light' | 'dark'] {
  const snapshot = useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => `${choice}:${resolvedTheme()}`,
    () => 'system:light',
  )
  const [picked, shown] = snapshot.split(':') as [ThemeChoice, 'light' | 'dark']
  return [picked, shown]
}
