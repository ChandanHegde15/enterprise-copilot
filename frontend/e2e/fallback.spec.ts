import { expect, test } from '@playwright/test'

import { HANDBOOK, ask, createWorkspace, devLogin, uniqueEmail, uploadAndWaitIndexed } from './helpers.ts'

// This project's API runs with LLM_ENABLED=false, like the free public deployment.
test('no model → answer from quoted, cited passages', async ({ page }) => {
  await devLogin(page, uniqueEmail('e2e.fallback'))
  await createWorkspace(page, 'E2E fallback')
  await uploadAndWaitIndexed(page, 'handbook.md', HANDBOOK)
  await page.getByRole('link', { name: 'Ask' }).click()

  const answer = await ask(page, 'How many days of paid annual leave does an employee get?')
  await expect(answer).toHaveAttribute('data-status', 'fallback')
  await expect(answer).toContainText('Answered with quoted passages')
  await expect(answer).toContainText('twenty-five days')

  await answer.getByRole('button', { name: /^Source 1:/ }).first().click()
  await expect(page.getByTestId('cited-passage')).toContainText('twenty-five days of paid annual leave')
})
