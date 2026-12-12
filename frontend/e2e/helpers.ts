import { expect, type Page } from '@playwright/test'

export const HANDBOOK = [
  '# Employee handbook',
  '',
  '## Leave',
  '',
  'Every employee receives twenty-five days of paid annual leave per calendar year.',
  'Unused leave of up to five days may be carried over to the next year.',
  '',
  '## Travel',
  '',
  'Book business travel through the travel portal at least fourteen days before departure.',
  '',
].join('\n')

export function uniqueEmail(prefix: string): string {
  return `${prefix}.${Date.now()}.${Math.floor(Math.random() * 1e6)}@example.com`
}

export async function devLogin(page: Page, email: string): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByRole('button', { name: 'Sign in without a password' }).click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'))
}

/** Signed in with no workspace yet: create one and land on its sources page. */
export async function createWorkspace(page: Page, name: string): Promise<string> {
  // First sign-in: the setup form also asks for the person's name and organization.
  const yourName = page.getByLabel('Your name')
  await yourName.or(page.getByLabel('Workspace name')).first().waitFor()
  if (await yourName.isVisible()) {
    await yourName.fill('E2E Person')
    await page.getByLabel('Your organization').fill('E2E Org')
  }
  await page.getByLabel('Workspace name').fill(name)
  await page.getByRole('button', { name: 'Create workspace' }).click()
  await expect(page.getByRole('heading', { name: 'Sources & documents' })).toBeVisible()
  return page.url().split('/w/')[1].split('/')[0]
}

export async function uploadAndWaitIndexed(page: Page, name: string, text: string): Promise<void> {
  await page.getByLabel('Choose files to upload').setInputFiles({
    name,
    mimeType: 'text/markdown',
    buffer: Buffer.from(text),
  })
  const row = page.getByTestId('document-row').filter({ hasText: name })
  await expect(row.getByText('Indexed')).toBeVisible({ timeout: 120_000 })
}

export async function ask(page: Page, question: string) {
  await page.getByLabel('Your question').fill(question)
  await page.getByLabel('Your question').press('Enter')
  // The question shows at once, before the answer arrives.
  await expect(page.getByTestId('question').filter({ hasText: question })).toBeVisible()
  const answer = page.getByTestId('answer').last()
  await expect(answer).toBeVisible({ timeout: 180_000 })
  return answer
}
