import { expect, test } from '@playwright/test'
import { mkdir } from 'node:fs/promises'

test('bare planner uses the expanded viewport and area-wide search after refresh', async ({ page }) => {
  const status = await (await page.request.get('/api/v1/health')).json()
  expect(status.ready_areas).toContain('vesu-expanded')
  await page.setViewportSize({ width: 1440, height: 900 })
  const viewport = page.waitForResponse(r => r.url().includes('/areas/vesu-expanded/viewport?') && r.ok())
  await page.goto('/map')
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
  await viewport
  await expect(page.getByTestId('map')).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30_000 })
  await mkdir('../outputs/stage-g3.1', { recursive: true })
  await page.screenshot({ path: '../outputs/stage-g3.1/expanded-default.png' })

  await page.reload()
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
  const search = page.getByRole('combobox', { name: 'Enter starting location' })
  for (const [query, expected] of [['Magnus Shopping', /Magnus Shopping Mall/], ['Starbucks', /Starbucks/]] as const) {
    const pending = page.waitForResponse(r => r.url().endsWith('/vesu-expanded/place-search') && r.ok())
    await search.fill(query)
    const response = await pending
    expect(response.request().postDataJSON().query).toBe(query)
    await expect(page.getByRole('option', { name: expected }).first()).toBeVisible()
  }
})

test('explicit pilot links and a selected area survive refresh', async ({ page }) => {
  await page.goto('/?area=vesu&view=walk#trip')
  await expect(page).toHaveURL(/\/map\?area=vesu&view=walk#trip$/)
  const pilot = page.getByRole('combobox', { name: 'Pilot area' })
  await expect(pilot).toHaveValue('vesu')
  await expect(pilot.locator('option[value="vidyavihar"]')).toHaveCount(1)
  await pilot.selectOption('vidyavihar')
  await expect(page).toHaveURL(/\/map\?area=vidyavihar&view=walk#trip$/)
  await page.reload()
  await expect(pilot).toHaveValue('vidyavihar')
  await expect(page.getByRole('combobox', { name: 'Enter starting location' })).toHaveValue('Mapped junction A')
  await page.goto('/map?area=vesu-expanded')
  await expect(pilot).toHaveValue('vesu-expanded')
})

test('unavailable expanded area is announced without silently changing the selected snapshot', async ({ page }) => {
  await page.route('**/api/v1/areas', async route => {
    const response = await route.fetch()
    const areas = await response.json() as { area_id: string }[]
    await route.fulfill({ response, json: areas.filter(area => area.area_id !== 'vesu-expanded') })
  })
  await page.route('**/areas/vesu-expanded/context', route =>
    route.fulfill({ status: 503, json: { error: { code: 'network_unavailable', message: 'The pilot snapshot is unavailable.' } } }))
  await page.goto('/map')
  const pilot = page.getByRole('combobox', { name: 'Pilot area' })
  await expect(pilot).toHaveValue('vesu-expanded')
  await expect(page.getByRole('alert')).toContainText('Vesu, Surat · 5 km is unavailable')
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeDisabled()
  await pilot.selectOption('vesu')
  await expect(page).toHaveURL(/\/map\?area=vesu$/)
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeEnabled()
})
