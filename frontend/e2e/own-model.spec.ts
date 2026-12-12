import { expect, test } from '@playwright/test'

import { HANDBOOK, ask, createWorkspace, devLogin, uniqueEmail, uploadAndWaitIndexed } from './helpers.ts'

/**
 * Bring your own model, as on the free public deployment: this project's API has no model
 * (LLM_ENABLED=false). The browser calls a local Ollama with Qwen3 (default the 11435 server;
 * E2E_BROWSER_MODEL_URL overrides), the server checks the reply and stores the answer.
 */
const LOCAL_URL = process.env.E2E_BROWSER_MODEL_URL ?? 'http://127.0.0.1:11435'

test('my local model writes the answer; the server checks and stores it', async ({ page }) => {
  await devLogin(page, uniqueEmail('e2e.own-model'))
  await createWorkspace(page, 'E2E own model')
  await uploadAndWaitIndexed(page, 'handbook.md', HANDBOOK)
  await page.getByRole('link', { name: 'Ask' }).click()

  // Choose "My local model", test the connection, save.
  await page.getByTestId('model-badge').click()
  const dialog = page.getByRole('dialog', { name: 'Answer model' })
  await dialog.getByRole('radio', { name: /My local model/ }).check()
  await dialog.getByLabel('Server address').fill(LOCAL_URL)
  await dialog.getByLabel('Model', { exact: true }).fill('qwen3:4b')
  await dialog.getByRole('button', { name: 'Test connection' }).click()
  await expect(dialog.getByText('Connected. This browser can reach the model.')).toBeVisible()
  // Cloud keys are off until the owner allows them.
  await expect(dialog.getByRole('radio', { name: /My API key/ })).toBeDisabled()
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByTestId('model-badge')).toContainText('Local: qwen3:4b')

  const answer = await ask(page, 'How many days of paid annual leave does an employee get?')
  await expect(answer).toHaveAttribute('data-status', 'answered')
  await expect(answer).toContainText(/twenty-five|25/i)
  await answer.getByRole('button', { name: 'Details' }).click()
  await expect(answer).toContainText('browser-local:qwen3:4b')

  // Stored like any answer: still there after a reload, citations open the passage.
  await page.reload()
  const stored = page.getByTestId('answer').last()
  await expect(stored).toHaveAttribute('data-status', 'answered')
  await stored.getByRole('button', { name: /^Source 1:/ }).first().click()
  await expect(page.getByTestId('cited-passage')).toContainText('twenty-five days of paid annual leave')
  await page.keyboard.press('Escape')

  // A question the documents do not cover is answered by the server without the model.
  const offTopic = await ask(page, 'What is the boiling point of mercury in kelvin?')
  await expect(offTopic).toHaveAttribute('data-status', 'insufficient_evidence')

  // The owner allows cloud keys; the option becomes available.
  await page.getByRole('link', { name: 'Members' }).click()
  await page.getByRole('switch', { name: /own cloud API keys/ }).click()
  await expect(page.getByRole('switch', { name: /own cloud API keys/ })).toHaveAttribute('aria-checked', 'true')
  await page.getByRole('link', { name: 'Ask' }).click()
  await page.getByTestId('model-badge').click()
  await expect(page.getByRole('dialog', { name: 'Answer model' }).getByRole('radio', { name: /My API key/ })).toBeEnabled()
})
