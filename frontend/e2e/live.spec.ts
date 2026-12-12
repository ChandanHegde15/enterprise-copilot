import { expect, test } from '@playwright/test'

import { HANDBOOK, ask, createWorkspace, devLogin, uniqueEmail, uploadAndWaitIndexed } from './helpers.ts'

test('login → upload → ask → citation opens the passage', async ({ page }) => {
  await devLogin(page, uniqueEmail('e2e.live'))
  await createWorkspace(page, 'E2E handbook')
  await uploadAndWaitIndexed(page, 'handbook.md', HANDBOOK)

  await page.getByRole('link', { name: 'Ask' }).click()
  await expect(page.getByRole('heading', { name: 'Ask your documents' })).toBeVisible()
  // "/" focuses the question box.
  await page.keyboard.press('/')
  await expect(page.getByLabel('Your question')).toBeFocused()

  const answer = await ask(page, 'How many days of paid annual leave does an employee get?')
  await expect(answer).toHaveAttribute('data-status', 'answered')
  await expect(answer).toContainText(/twenty-five|25/i)

  // A citation chip opens the evidence panel with the quote highlighted.
  const chip = answer.getByRole('button', { name: /^Source 1:/ }).first()
  await chip.hover()
  await expect(page.getByRole('tooltip')).toContainText('handbook.md')
  await chip.click()
  const panel = page.getByTestId('evidence-panel')
  await expect(panel).toBeVisible()
  await expect(panel).toContainText('handbook.md')
  await expect(panel.getByTestId('cited-passage')).toContainText('twenty-five days of paid annual leave')
  await expect(panel.locator('mark').first()).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()

  // Feedback and details.
  await answer.getByRole('button', { name: 'Helpful', exact: true }).click()
  await expect(answer.getByRole('button', { name: 'Helpful', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await answer.getByRole('button', { name: 'Details' }).click()
  await expect(answer).toContainText('hybrid')

  // The conversation is in the history, under its own URL, and survives a reload.
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/)
  await page.reload()
  await expect(page.getByTestId('answer')).toHaveCount(1)
  await expect(page.getByRole('navigation', { name: 'Conversations' })).toContainText('How many days')

  // A question the documents do not cover → insufficient evidence, not an answer.
  const offTopic = await ask(page, 'What is the boiling point of mercury in kelvin?')
  await expect(offTopic).toHaveAttribute('data-status', 'insufficient_evidence')
  await expect(offTopic).toContainText('Not enough evidence to answer')

  // Delete the conversation.
  const item = page.getByRole('navigation', { name: 'Conversations' }).getByRole('listitem').first()
  await item.hover()
  await item.getByRole('button', { name: /Delete conversation/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await expect(page.getByText('Your questions will appear here')).toBeVisible()
})

test('owner adds a viewer who can only read, then makes them an admin', async ({ page, browser }) => {
  const memberEmail = uniqueEmail('e2e.member')
  const memberContext = await browser.newContext({ baseURL: 'http://127.0.0.1:5173' })
  const memberPage = await memberContext.newPage()
  await devLogin(memberPage, memberEmail) // must have signed in once

  await devLogin(page, uniqueEmail('e2e.owner'))
  const workspaceId = await createWorkspace(page, 'E2E team')
  await page.getByRole('link', { name: 'Members' }).click()

  // Someone who never signed in: the server's message is shown.
  await page.getByLabel('Add someone by email').fill(uniqueEmail('e2e.nobody'))
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByText('No user with this email has signed in yet')).toBeVisible()

  await page.getByLabel('Add someone by email').fill(memberEmail)
  await page.getByRole('combobox', { name: 'Role', exact: true }).selectOption('viewer')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByTestId('member-row')).toHaveCount(2)

  // A viewer reads and asks, but cannot upload or manage people.
  await memberPage.goto(`/w/${workspaceId}/sources`)
  await expect(memberPage.getByText(/You are a viewer here/)).toBeVisible()
  await expect(memberPage.getByTestId('dropzone')).toHaveCount(0)
  await memberPage.goto(`/w/${workspaceId}/members`)
  await expect(memberPage.getByText(/Only the owner .* or an admin can add people/)).toBeVisible()
  await expect(memberPage.getByRole('button', { name: 'Add', exact: true })).toHaveCount(0)

  // The owner makes them an admin: they can now add people, but owner-only settings stay locked.
  await page.getByRole('combobox', { name: `Role of ${memberEmail}` }).selectOption('admin')
  await expect(page.getByText(/is now admin/)).toBeVisible()
  await memberPage.reload()
  await expect(memberPage.getByLabel('Add someone by email')).toBeVisible()
  await expect(memberPage.getByRole('switch', { name: /own cloud API keys/ })).toBeDisabled()
  await expect(memberPage.getByRole('button', { name: 'Delete workspace' })).toHaveCount(0)
  await memberContext.close()
})

test('an invitation link brings in someone who was not signed in; the owner deletes the workspace', async ({ page, browser }) => {
  await devLogin(page, uniqueEmail('e2e.inviter'))
  const workspaceId = await createWorkspace(page, 'E2E invited team')
  await page.getByRole('link', { name: 'Members' }).click()
  await page.getByRole('button', { name: 'Create link' }).click()
  const link = await page.getByLabel('Invitation link', { exact: true }).inputValue()
  expect(link).toContain('/join#')

  // A newcomer opens the link signed out: signs in, comes back to /join, joins.
  const guestContext = await browser.newContext({ baseURL: 'http://127.0.0.1:5173' })
  const guest = await guestContext.newPage()
  await guest.goto(link)
  await guest.waitForURL(/\/login/)
  expect(guest.url()).not.toContain(link.split('#')[1])
  await guest.getByLabel('Email').fill(uniqueEmail('e2e.guest'))
  await guest.getByRole('button', { name: 'Sign in without a password' }).click()
  await expect(guest.getByRole('heading', { name: 'E2E invited team' })).toBeVisible()
  await guest.getByRole('button', { name: 'Join workspace' }).click()
  await guest.waitForURL(new RegExp(`/w/${workspaceId}/chat`))

  await page.reload()
  await expect(page.getByTestId('member-row')).toHaveCount(2)
  await expect(page.getByText(/used 1 of 10/)).toBeVisible()

  // The owner deletes the workspace; the newcomer loses it too.
  await page.getByRole('button', { name: 'Delete workspace' }).click()
  await page.getByLabel(/Type the workspace name/).fill('E2E invited team')
  await page.getByRole('button', { name: 'Delete forever' }).click()
  await page.waitForURL((url) => url.pathname === '/')
  const gone = await guest.request.get(`http://127.0.0.1:5173/api/v1/workspaces/${workspaceId}`)
  expect(gone.status()).toBe(404)
  await guestContext.close()
})
