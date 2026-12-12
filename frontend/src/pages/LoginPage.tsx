import { FileSearch, LockKeyhole, Quote } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router'

import { useDevLogin, useMe, useProviders } from '../api/hooks'
import { rememberNext, safeNext } from '../auth/next'
import { Logo } from '../components/Logo'
import { ThemeToggle } from '../components/ThemeToggle'
import { Button, ErrorNotice, Field, Skeleton, Spinner } from '../components/ui'

function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" className="size-4" aria-hidden>
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  )
}

const POINTS = [
  { icon: Quote, text: 'Every answer cites the passage it comes from.' },
  { icon: FileSearch, text: 'Says so when your documents do not cover a question.' },
  { icon: LockKeyhole, text: 'Each workspace sees only its own documents.' },
]

/** Reasons the API puts in /login?error=… after a failed Google sign-in (fixed codes only). */
const SIGN_IN_ERRORS: Record<string, string> = {
  cancelled: 'Google sign-in was cancelled. Try again when you are ready.',
  expired: 'The sign-in took too long or was started in another tab. Please start again.',
  account_conflict:
    'This email is already linked to a different Google account. Sign in with that account.',
  unavailable: 'Sign-in is temporarily unavailable. Please try again in a minute.',
  failed: 'Google sign-in did not complete. Please try again.',
}

export function LoginPage() {
  const me = useMe()
  const providers = useProviders()
  const devLogin = useDevLogin()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const next = safeNext(params.get('next'))
  const signInError = params.get('error')
  const signInMessage = signInError ? (SIGN_IN_ERRORS[signInError] ?? SIGN_IN_ERRORS.failed) : null
  const [email, setEmail] = useState('')

  if (me.data) return <Navigate to={next ?? '/'} replace />

  const onGoogle = () => {
    rememberNext(next)
    window.location.assign('/api/v1/auth/google/login')
  }

  const onDevLogin = (event: FormEvent) => {
    event.preventDefault()
    devLogin.mutate(
      { email: email.trim() },
      { onSuccess: () => navigate(next ?? '/', { replace: true }) },
    )
  }

  return (
    <div className="grid min-h-full lg:grid-cols-[1fr_1.1fr]">
      <aside className="hidden flex-col justify-between bg-brand p-10 text-on-accent lg:flex">
        <Logo inverted />
        <div className="max-w-md">
          <h1 className="text-3xl leading-tight font-semibold tracking-tight">
            Answers from your company's documents, with the proof attached.
          </h1>
          <ul className="mt-8 space-y-4">
            {POINTS.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-start gap-3 text-[#d9e6f5]">
                <Icon className="mt-0.5 size-5 shrink-0 text-[#fcd34d]" aria-hidden />
                <span>{text}</span>
              </li>
            ))}
          </ul>
        </div>
        <p className="text-xs text-[#b4cdea]">Your documents stay in your workspace. Answers can use no model, your own local model or your own API key.</p>
      </aside>

      <main className="relative flex items-center justify-center p-6">
        <ThemeToggle className="absolute top-4 right-4" />
        <div className="w-full max-w-sm">
          <div className="mb-8 lg:hidden">
            <Logo />
          </div>
          <h2 className="text-xl font-semibold text-slate-900">Sign in</h2>
          <p className="mt-1 text-sm text-slate-600">Use your work account to continue.</p>

          <div className="mt-6 space-y-6">
            {signInMessage && (
              <p role="alert" className="rounded-md bg-red-50 px-4 py-3 text-sm text-red-800">
                {signInMessage}
              </p>
            )}
            {providers.isPending && <Skeleton className="h-10 w-full" />}
            {providers.isError && (
              <ErrorNotice
                message={providers.error.message}
                onRetry={() => void providers.refetch()}
              />
            )}

            {providers.data?.google && (
              <Button variant="secondary" className="h-10 w-full" icon={<GoogleMark />} onClick={onGoogle}>
                Continue with Google
              </Button>
            )}

            {providers.data && !providers.data.google && !providers.data.dev_login && (
              <p className="rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-900">
                Sign-in is not configured on this server yet. Ask your administrator to set up
                Google Sign-In.
              </p>
            )}

            {providers.data?.dev_login && (
              <form onSubmit={onDevLogin} className="space-y-3 rounded-lg border border-dashed border-slate-300 p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
                    Development login
                  </span>
                  <span className="text-xs text-slate-400">local only</span>
                </div>
                <Field
                  label="Email"
                  type="email"
                  required
                  autoComplete="email"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  error={devLogin.isError ? devLogin.error.message : null}
                />
                <Button type="submit" variant="primary" className="w-full" loading={devLogin.isPending}>
                  Sign in without a password
                </Button>
              </form>
            )}

            {me.isFetching && !me.data && <Spinner label="Checking your session" />}
          </div>
        </div>
      </main>
    </div>
  )
}
