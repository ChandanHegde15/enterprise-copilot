import { execFileSync } from 'node:child_process'
import path from 'node:path'

import { expect, test } from '@playwright/test'

import { ask, devLogin, uniqueEmail } from './helpers.ts'

/**
 * README screenshots from the local stack (real API, real Qwen3): `npm run screenshots`.
 * Seeds the demo workspace for a fresh dev-login user, then saves PNGs in docs/screenshots.
 * Not part of `npm run e2e`.
 */
const backend = path.resolve(import.meta.dirname, '../../backend')
const out = path.resolve(import.meta.dirname, '../../docs/screenshots')
const python = path.join(backend, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const email = uniqueEmail('demo')

test.use({ viewport: { width: 1440, height: 900 } })

test('README screenshots', async ({ page }) => {
  execFileSync(python, ['-m', 'scripts.seed_demo', '--dev-login', email], { cwd: backend, stdio: 'inherit' })
  await devLogin(page, email)
  await expect(page).toHaveURL(/\/w\/[0-9a-f-]{36}\/chat/)

  // Sources and documents.
  await page.getByRole('link', { name: 'Sources' }).click()
  await expect(page.getByTestId('document-row')).toHaveCount(4)
  await expect(page.getByTestId('document-row').getByText('Indexed')).toHaveCount(4)
  await page.screenshot({ path: path.join(out, 'sources.png') })

  // A cited answer with the evidence panel open.
  await page.getByRole('link', { name: 'Ask' }).click()
  const answer = await ask(page, 'How many days of paid leave do I get, and can I carry unused days over?')
  await expect(answer).toHaveAttribute('data-status', 'answered')
  await answer.getByRole('button', { name: /^Source 1:/ }).first().click()
  await expect(page.getByTestId('evidence-panel').locator('mark').first()).toBeVisible()
  await page.mouse.move(0, 0)
  await page.screenshot({ path: path.join(out, 'chat-evidence.png') })
  await page.keyboard.press('Escape')

  // A question the documents do not cover.
  await page.getByRole('button', { name: 'New conversation' }).first().click()
  const declined = await ask(page, 'Do we get a bonus for referring a new employee?')
  await expect(declined).toHaveAttribute('data-status', 'insufficient_evidence')
  await page.screenshot({ path: path.join(out, 'chat-insufficient.png') })

  // A phone-sized screen: the history opens as a drawer.
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: 'History' }).click()
  await expect(page.getByRole('dialog', { name: 'Your conversations' })).toBeVisible()
  await page.screenshot({ path: path.join(out, 'mobile-history.png') })
})
