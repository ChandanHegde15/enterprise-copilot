import { ArrowUp } from 'lucide-react'
import { useEffect, useRef, type KeyboardEvent } from 'react'

import { Button } from '../ui'

const MAX_QUESTION_CHARS = 2000

/**
 * The question box. Enter sends, Shift+Enter adds a line, and "/" anywhere on the page (outside
 * other inputs) focuses it.
 */
export function Composer({
  value,
  onChange,
  onSend,
  busy,
  disabledReason,
}: {
  value: string
  onChange: (value: string) => void
  onSend: () => void
  busy: boolean
  disabledReason?: string | null
}) {
  const ref = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return
      const target = event.target as HTMLElement | null
      const typing =
        target &&
        (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)
      if (typing) return
      event.preventDefault()
      ref.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Grow with the text, up to a limit.
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [value])

  const canSend = value.trim().length > 0 && !busy && !disabledReason

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      if (canSend) onSend()
    }
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        if (canSend) onSend()
      }}
      className="rounded-lg border border-slate-300 bg-white shadow-sm focus-within:border-accent-500"
    >
      <label htmlFor="question" className="sr-only">
        Your question
      </label>
      <textarea
        id="question"
        ref={ref}
        rows={1}
        value={value}
        maxLength={MAX_QUESTION_CHARS}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
        disabled={Boolean(disabledReason)}
        placeholder={disabledReason ?? 'Ask a question about your documents…'}
        className="block max-h-[200px] w-full resize-none bg-transparent px-4 pt-3 text-sm outline-none placeholder:text-slate-400 disabled:cursor-not-allowed"
      />
      <div className="flex items-center justify-between px-3 pt-1 pb-2">
        <p className="text-xs text-slate-400">
          <kbd className="font-sans">Enter</kbd> to send · <kbd className="font-sans">Shift+Enter</kbd> new
          line · <kbd className="font-sans">/</kbd> to focus
        </p>
        <Button
          type="submit"
          size="sm"
          variant="primary"
          loading={busy}
          disabled={!canSend}
          aria-label="Send question"
          icon={busy ? undefined : <ArrowUp className="size-4" />}
        >
          Ask
        </Button>
      </div>
    </form>
  )
}
