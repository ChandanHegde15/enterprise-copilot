import '@testing-library/jest-dom/vitest'

import { cleanup } from '@testing-library/react'
import { afterAll, afterEach, beforeAll } from 'vitest'

import { reloadModelSettings } from '../lib/modelSettings'
import { setTheme } from '../lib/theme'
import { server } from './server'

beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
afterEach(() => {
  cleanup()
  server.resetHandlers()
  sessionStorage.clear()
  localStorage.clear()
  reloadModelSettings() // back to "No model"
  setTheme('system')
})
afterAll(() => server.close())

// jsdom lacks these; Radix and the chat page use them.
Element.prototype.scrollIntoView = function scrollIntoView() {}
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
