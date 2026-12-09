import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { Tooltip } from 'radix-ui'
import type { ReactElement } from 'react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { Toaster } from 'sonner'

import { routes } from '../router'

function client() {
  return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
}

/** The whole app at `path`, against the MSW handlers. */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const result = render(
    <QueryClientProvider client={client()}>
      <Tooltip.Provider delayDuration={0}>
        <RouterProvider router={router} />
        <Toaster />
      </Tooltip.Provider>
    </QueryClientProvider>,
  )
  return { ...result, router }
}

/** One component with the providers it needs. */
export function renderWithProviders(ui: ReactElement) {
  return render(
    <QueryClientProvider client={client()}>
      <Tooltip.Provider delayDuration={0}>{ui}</Tooltip.Provider>
    </QueryClientProvider>,
  )
}
