import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { WS } from '../test/fixtures'
import { renderApp } from '../test/render'

describe('ThemeToggle', () => {
  it('switches to dark and back, and remembers the choice on this device', async () => {
    const user = userEvent.setup()
    renderApp(`/w/${WS}/chat`)

    await user.click(await screen.findByRole('button', { name: /Change theme/ }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Dark' }))
    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('ec-theme')).toBe('dark')

    await user.click(screen.getByRole('button', { name: /Theme: Dark/ }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Light' }))
    expect(document.documentElement).not.toHaveClass('dark')
    expect(localStorage.getItem('ec-theme')).toBe('light')

    await user.click(screen.getByRole('button', { name: /Theme: Light/ }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Match system' }))
    expect(localStorage.getItem('ec-theme')).toBeNull()
  })

  it('is on the sign-in page too', async () => {
    renderApp('/login')
    expect(await screen.findByRole('button', { name: /Change theme/ })).toBeInTheDocument()
  })
})
