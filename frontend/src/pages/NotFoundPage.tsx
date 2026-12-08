import { Link } from 'react-router'

import { Logo } from '../components/Logo'

export function NotFoundPage({ message = 'This page does not exist.' }: { message?: string }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 p-6 text-center">
      <Logo />
      <p className="text-sm text-slate-600">{message}</p>
      <Link to="/" className="text-sm font-medium text-accent-600 hover:underline">
        Go to your workspaces
      </Link>
    </div>
  )
}
