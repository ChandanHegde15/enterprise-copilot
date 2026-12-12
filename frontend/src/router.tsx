import { createBrowserRouter, Navigate, type RouteObject } from 'react-router'

import { RequireAuth } from './auth/RequireAuth'
import { AppShell } from './components/AppShell'
import { HomePage } from './pages/HomePage'
import { LoginPage } from './pages/LoginPage'
import { NotFoundPage } from './pages/NotFoundPage'

/** The app's routes (tests render them in a memory router). */
export const routes: RouteObject[] = [
  { path: '/login', element: <LoginPage /> },
  // Invitation links (/join#<token>): handles signing in itself, so the token never enters a URL.
  { path: '/join', lazy: async () => ({ Component: (await import('./pages/JoinPage')).JoinPage }) },
  {
    element: <RequireAuth />,
    children: [
      { path: '/', element: <HomePage /> },
      {
        path: '/w/:workspaceId',
        element: <AppShell />,
        children: [
          { index: true, element: <Navigate to="chat" replace /> },
          // Pages load on demand: the login page doesn't download the chat.
          { path: 'chat/:conversationId?', lazy: async () => ({ Component: (await import('./pages/ChatPage')).ChatPage }) },
          { path: 'sources', lazy: async () => ({ Component: (await import('./pages/SourcesPage')).SourcesPage }) },
          { path: 'members', lazy: async () => ({ Component: (await import('./pages/MembersPage')).MembersPage }) },
        ],
      },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
]

export const router = createBrowserRouter(routes)
