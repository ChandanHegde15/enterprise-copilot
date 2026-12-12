import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Tooltip } from 'radix-ui'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router/dom'

import { ApiError, onUnauthorized } from './api/client'
import { keys, setSignedInUser } from './api/hooks'
import { ThemedToaster } from './components/ThemeToggle'
import { initTheme } from './lib/theme'
import { router } from './router'
import './index.css'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      refetchOnWindowFocus: true,
      // Retry network hiccups and 5xx, never a client error (404, 401, 422...).
      retry: (failures, error) =>
        failures < 2 && (!(error instanceof ApiError) || error.status === 0 || error.status >= 500),
    },
  },
})

initTheme()

// Any 401 (an expired session) sends the user back to the login page.
onUnauthorized(() => {
  if (queryClient.getQueryData(keys.me) !== null) setSignedInUser(queryClient, null)
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <Tooltip.Provider delayDuration={250}>
        <RouterProvider router={router} />
        <ThemedToaster />
      </Tooltip.Provider>
    </QueryClientProvider>
  </StrictMode>,
)
