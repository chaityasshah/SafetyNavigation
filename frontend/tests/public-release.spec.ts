import { expect, test } from '@playwright/test'

test('public credits link to a matching downloadable data offer', async ({ page }) => {
  test.skip(process.env.SAFETYNAV_PUBLIC_RELEASE_TEST !== '1', 'Requires the verified public bundle')
  await page.goto('/')
  await page.locator('.credits summary').click()
  await page.getByRole('link', { name: 'Data download and licences' }).click()
  await expect(page).toHaveURL(/\/data\/$/)
  await expect(page.getByRole('heading', { name: 'Machine-readable database' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Download the database archive' }))
    .toHaveAttribute('href', 'safetynavigation-data.zip')
  await expect(page.locator('code')).toHaveText(/^[a-f0-9]{64}$/)
  await page.getByRole('link', { name: 'Return to the navigation application' }).click()
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
  await expect(page.getByRole('link', { name: 'Data download and licences' })).toHaveAttribute('href', '/data/')
})
