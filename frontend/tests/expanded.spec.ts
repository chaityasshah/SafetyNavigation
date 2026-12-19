import { expect, test } from '@playwright/test'

test('expanded Vesu loads bounded data, searches locally and lazily renders VIIRS', async ({ page }) => {
  const health = await page.request.get('/api/v1/health')
  const status = await health.json()
  test.skip(!status.ready_areas?.includes('vesu-expanded'), 'Expanded API disabled')
  await page.goto('/map?area=vesu-expanded')
  const pilot = page.getByRole('combobox', { name: 'Pilot area' })
  await expect(pilot).toHaveValue('vesu-expanded')
  await expect(page.getByTestId('map')).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30_000 })
  const start = page.getByRole('combobox', { name: 'Enter starting location' })
  await start.fill('Reliance Market')
  await expect(page.getByRole('option', { name: /Reliance Market/i }).first()).toBeVisible()
  await page.getByRole('option', { name: /Reliance Market/i }).first().click()
  await expect(page.getByLabel('Start access')).toContainText('Approximate approach on reported access road')
  const mapLayers = page.locator('summary[aria-label="Map layers"]')
  await mapLayers.click()
  await page.getByText('Satellite and Environment', { exact: true }).click()
  const raster = page.waitForResponse((response) => response.url().endsWith('/vesu-expanded/layers/viirs.png'))
  await page.getByRole('switch', { name: /VIIRS/i }).click()
  expect((await raster).ok()).toBeTruthy()
  await expect(page.getByTestId('map')).toHaveAttribute('data-raster-rendered', 'viirs')
})


test('expanded society search is area-wide, accepts typos, and preserves optional access adjustment', async ({ page }) => {
  const health = await page.request.get('/api/v1/health')
  test.skip(!(await health.json()).ready_areas?.includes('vesu-expanded'), 'Expanded API disabled')
  await page.goto('/map?area=vesu-expanded')
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
  const destination = page.getByRole('combobox', { name: 'Enter destination' })
  await destination.fill('Neelkanth Vihar')
  await expect(page.getByText('No matching place or address in this pilot.')).toBeVisible()
  await destination.fill('Shivlaik Heights')
  await page.getByRole('option', { name: /Shivalik Heights/i }).click()
  await expect(destination).toHaveValue('Shivalik Heights')
  await expect(page.getByLabel('Destination access')).toContainText('Approximate place point')
  await expect(page.getByRole('button', { name: 'Choose end on map' })).toBeEnabled()
  const origin = page.getByRole('combobox', { name: 'Enter starting location' })
  await origin.fill('Jash res')
  await page.getByRole('option', { name: /Jash Residency/i }).click()
  await expect(origin).toHaveValue('Jash Residency')
})


test('the online basemap is opt-in and an unavailable style falls back without losing the local map', async ({ page }) => {
  const requests: string[] = []
  await page.route('https://tiles.openfreemap.org/**', (route) => {
    requests.push(route.request().url())
    return route.abort('internetdisconnected')
  })
  await page.goto('/map?area=vesu-expanded')
  const map = page.getByTestId('map')
  await expect(map).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30_000 })
  await expect(map).toHaveAttribute('data-basemap', 'local')
  expect(requests).toHaveLength(0)
  await page.locator('summary[aria-label="Map layers"]').click()
  await page.getByLabel('Basemap style').selectOption('liberty')
  await expect(page.getByText('OpenFreeMap unavailable. Showing the local map.')).toBeVisible()
  await expect(map).toHaveAttribute('data-streets-rendered', 'true')
  await expect(map).toHaveAttribute('data-basemap', 'local')
  expect(requests).toEqual(['https://tiles.openfreemap.org/styles/liberty'])
})



test('area-wide search adds known schools and shopping centres without broad substring guesses', async ({ page }) => {
  const root = '/api/v1/areas/vesu-expanded/place-search'
  const health = await page.request.get('/api/v1/health')
  test.skip(!(await health.json()).ready_areas?.includes('vesu-expanded'), 'Expanded API disabled')
  for (const [query, title, category] of [
    ['J H Ambani Saraswati', /J H Ambani Saraswati Vidyamandir/i, 'school'],
    ['Magnus Shopping', /Magnus Shopping Mall/i, 'commercial_complex'],
  ] as const) {
    const response = await page.request.post(root, { data: { query } })
    const result = (await response.json()).features[0].properties
    expect(result.name).toMatch(title)
    expect(result.category).toBe(category)
    expect(result.source_records.length).toBeGreaterThan(0)
  }
  const response = await page.request.post(root, { data: { query: 'Aster' } })
  const titles = (await response.json()).features.map((item: { properties: { name: string } }) => item.properties.name)
  expect(titles).not.toContain('Blaster Family Spot')
  expect(titles).not.toContain('Bare Bean Roastery')
})

test('expanded brand matches show local descriptions and preview without choosing an endpoint', async ({ page }) => {
  const health = await page.request.get('/api/v1/health')
  test.skip(!(await health.json()).ready_areas?.includes('vesu-expanded'), 'Expanded API disabled')
  await page.goto('/map?area=vesu-expanded')
  const search = page.getByRole('combobox', { name: 'Enter starting location' })
  await search.fill('Starbucks')
  const results = page.getByRole('option', { name: /Starbucks/i })
  await expect(results.nth(1)).toBeVisible()
  const labels = await results.allTextContents()
  expect(new Set(labels).size).toBeGreaterThan(1)
  expect(labels.join(' ')).not.toContain('5 km')
  await results.first().waitFor()
  await page.getByRole('button', { name: /Preview Starbucks on map/ }).first().click()
  await expect(page.getByLabel('Map preview for Starbucks', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeDisabled()
})
