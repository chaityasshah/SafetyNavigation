import { expect, test, type Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import type { PlaceInventory } from '../src/api'

const output = resolve('../outputs/phase8')

async function openPilot(page: Page, area: 'vesu' | 'vidyavihar' = 'vesu') {
  await page.goto('/map?area=vesu')
  const pilot = page.getByRole('combobox', { name: 'Pilot area' })
  await expect(pilot.locator('option[value="vesu"]')).toHaveCount(1)
  await expect(pilot.locator('option[value="vidyavihar"]')).toHaveCount(1)
  if (area !== 'vesu') await pilot.selectOption(area)
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeEnabled()
  await expect(page.getByTestId('map')).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30_000 })
  await page.evaluate(() => document.fonts.ready)
}

async function capture(page: Page, name: string) {
  await mkdir(output, { recursive: true })
  await page.screenshot({ path: resolve(output, name + '.png'), animations: 'disabled' })
}

test('both pilots search local names, with partial and typo-tolerant matching', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openPilot(page)
  const start = page.getByRole('combobox', { name: 'Enter starting location' })
  const end = page.getByRole('combobox', { name: 'Enter destination' })
  await page.getByRole('button', { name: 'Find Routes' }).click()
  await expect(page.locator('.route-card').first()).toBeVisible()
  await page.getByRole('button', { name: 'Clear origin' }).click()
  await expect(start).toHaveValue('')
  await expect(page.getByRole('button', { name: 'Use map centre' })).toHaveCount(0)
  await expect(page.locator('.route-card')).toHaveCount(0)
  await start.fill('rElainCe mar')
  await expect(page.getByRole('option', { name: /^Reliance Market/ })).toBeVisible()
  await capture(page, 'vesu-search')
  await start.press('ArrowDown')
  await expect(start).toHaveAttribute('aria-activedescendant', /-0$/)
  await start.press('Enter')
  await expect(start).toHaveValue('Reliance Market')
  await end.fill('no-nearby-establishment-000')
  await expect(page.getByText('No matching place or address in this pilot.')).toBeVisible()
  await end.fill('Ankur')
  await expect(page.getByRole('option', { name: /^Ankur Children Hospital/ })).toBeVisible()
  await page.getByRole('option', { name: /^Ankur Children Hospital/ }).click()
  await expect(page.locator('.map-pin.destination')).toContainText('Ankur Children Hospital')

  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('combobox', { name: 'Pilot area' }).selectOption('vidyavihar')
  await start.fill('zzq unknown address 9988')
  await expect(page.getByText('No matching place or address in this pilot.')).toBeVisible()
  await start.fill('vidyavih')
  const landmark = page.getByRole('option', { name: /Vidyavihar.*Transit landmark/ })
  await expect(landmark).toBeVisible()
  await capture(page, 'vidyavihar-mobile-search')
  await landmark.click()
  await expect(start).toHaveValue('Vidyavihar')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test('Vesu raster layers have legends, same-origin PNG tiles and opacity control', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openPilot(page)
  const layer = page.getByLabel('Map layers')
  await layer.click()
  for (const name of ['Infrastructure', 'Satellite and Environment', 'Evidence Availability']) {
    await page.getByText(name, { exact: true }).click()
  }
  await expect(page.getByRole('switch', { name: 'Building footprints' })).toBeChecked()
  await expect(page.getByRole('switch', { name: 'Shops & supermarkets' })).toBeChecked()
  await expect(page.getByRole('switch', { name: /Historical imagery coverage/ })).toBeDisabled()
  await expect(page.getByText('No matching derived imagery coverage available for this pilot.')).toBeVisible()
  await capture(page, 'vesu-buildings-and-places')
  const footprints = page.getByRole('switch', { name: 'Building footprints' })
  await footprints.uncheck()
  await expect(page.getByRole('link', { name: 'Google Open Buildings' })).toHaveCount(0)
  await footprints.check()
  for (const [id, title, legend] of [
    ['viirs', 'VIIRS nighttime radiance', 'nW/cm²/sr'],
    ['landcover', 'Dynamic World land cover', 'Modal class'],
    ['built', 'Built-up probability', '% class probability'],
    ['trees', 'Tree-cover probability', '% class probability'],
  ]) {
    const checkbox = page.getByRole('switch', { name: title })
    await expect(checkbox).not.toBeChecked()
    const image = page.waitForResponse((response) => response.url().endsWith('/layers/' + id + '.png'))
    await checkbox.check()
    const response = await image
    expect(response.ok()).toBeTruthy()
    expect(response.headers()['content-type']).toContain('image/png')
    expect((await response.body()).byteLength).toBeLessThan(20_000)
    await expect(page.getByTestId('map')).toHaveAttribute('data-raster-rendered', id)
    await expect(page.getByText(legend, { exact: true })).toBeVisible()
    const opacity = page.locator('.opacity-control output')
    const initial = await opacity.innerText()
    await page.getByRole('slider', { name: 'Overlay opacity' }).press('ArrowRight')
    await expect(opacity).not.toHaveText(initial)
    await page.locator('.raster-legend').scrollIntoViewIfNeeded()
    await capture(page, 'vesu-' + id)
    await checkbox.uncheck()
    await expect(page.getByTestId('map')).not.toHaveAttribute('data-raster-rendered', id)
  }
  await page.getByRole('switch', { name: 'Segment environmental context' }).check()
  await expect(page.getByTestId('map')).toHaveAttribute('data-segment-context-rendered', 'true')
  await capture(page, 'vesu-segment-context')
})

test('Vidyavihar imagery follows the selected runtime availability policy', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openPilot(page, 'vidyavihar')
  await page.getByLabel('Map layers').click()
  await page.getByText('Satellite and Environment', { exact: true }).click()
  await page.getByText('Evidence Availability', { exact: true }).click()
  await expect(page.getByRole('switch', { name: 'VIIRS nighttime radiance' })).toBeEnabled()
  await expect(page.getByText(/Partial mapped place and address inventory/)).toBeVisible()
  const imagery = page.getByRole('switch', { name: 'Historical imagery coverage' })
  const availability = await page.request.get('/api/v1/areas/vidyavihar/layers')
  expect(availability.ok()).toBeTruthy()
  if (!(await availability.json()).imagery) {
    await expect(imagery).toBeDisabled()
    await expect(page.getByText('No matching derived imagery coverage available for this pilot.')).toBeVisible()
    expect((await page.request.get('/api/v1/areas/vidyavihar/segments/imagery')).status()).toBe(404)
    await expect(page.getByTestId('map')).not.toHaveAttribute('data-imagery-rendered', 'true')
    return
  }
  const response = page.waitForResponse((response) => response.url().endsWith('/segments/imagery'))
  await page.getByRole('switch', { name: 'Historical imagery coverage' }).check()
  const result = await response
  expect(result.ok()).toBeTruthy()
  const values = (await result.json()).features
  expect(values).toHaveLength(1065)
  expect(new Set(values.map((row: { properties: { coverage: string } }) => row.properties.coverage)))
    .toEqual(new Set(['recent', 'historical', 'unavailable']))
  expect(values.every((row: { properties: object }) => Object.keys(row.properties).join() === 'coverage')).toBeTruthy()
  await expect(page.getByTestId('map')).toHaveAttribute('data-imagery-rendered', 'true')
  await expect(page.getByText('Earlier historical coverage only')).toBeVisible()
  await expect(page.getByText('No coverage in export')).toBeVisible()
  await page.locator('.imagery-legend').scrollIntoViewIfNeeded()
  await capture(page, 'vidyavihar-imagery')
  await page.getByRole('switch', { name: 'Historical imagery coverage' }).uncheck()
  await expect(page.getByTestId('map')).not.toHaveAttribute('data-imagery-rendered', 'true')
  const overlay = page.waitForResponse((response) => response.url().endsWith('/vidyavihar/layers/viirs.png'))
  await page.getByRole('switch', { name: 'VIIRS nighttime radiance' }).check()
  expect((await overlay).ok()).toBeTruthy()
  await expect(page.getByTestId('map')).toHaveAttribute('data-raster-rendered', 'viirs')
  await page.locator('.raster-legend').scrollIntoViewIfNeeded()
  await capture(page, 'vidyavihar-viirs')
  const inventory = await page.request.get('/api/v1/areas/vidyavihar/places')
  const places: PlaceInventory = await inventory.json()
  expect(places.features.some((point) => point.properties.category === 'transit')).toBeTruthy()
})


async function mapPixel(page: Page, colors: [number, number, number][]) {
  const shot = (await page.screenshot()).toString('base64')
  return page.evaluate(async ({ shot, colors }) => {
    const picture = new Image()
    picture.src = 'data:image/png;base64,' + shot
    await picture.decode()
    const canvas = document.createElement('canvas')
    canvas.width = picture.width
    canvas.height = picture.height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('Could not inspect the browser screenshot')
    context.drawImage(picture, 0, 0)
    const data = context.getImageData(0, 0, picture.width, picture.height).data
    for (let y = 140; y < 740; y++) {
      for (let x = 520; x < 1200; x++) {
        const i = (y * picture.width + x) * 4
        if (colors.some((rgb) => rgb.every((number, c) => Math.abs(number - data[i + c]) < 3))) {
          return { x, y }
        }
      }
    }
    return null
  }, { shot, colors })
}

test('clusters expand and a real place popup can set a walking endpoint', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const places = page.waitForResponse((response) => response.url().endsWith('/vesu/places'))
  await openPilot(page)
  expect((await places).ok()).toBeTruthy()
  await page.getByRole('button', { name: 'Zoom out' }).click()
  let cluster: { x: number; y: number } | null = null
  await expect.poll(async () => {
    cluster = await mapPixel(page, [[36, 84, 104]])
    return Boolean(cluster)
  }).toBeTruthy()
  if (!cluster) throw new Error('Cluster marker was not rendered')
  await capture(page, 'vesu-poi-clusters')
  const before = await page.locator('.map-pin.origin').boundingBox()
  const { x, y } = cluster as { x: number; y: number }
  await page.mouse.click(x, y)
  await expect.poll(async () => {
    const after = await page.locator('.map-pin.origin').boundingBox()
    return Boolean(before && after && Math.hypot(after.x - before.x, after.y - before.y) > 12)
  }).toBeTruthy()
  const item = await mapPixel(page, [[117, 208, 219], [239, 175, 117], [249, 168, 206], [167, 206, 165]])
  if (!item) throw new Error('No unclustered mapped place appeared after expansion')
  await page.mouse.click(item.x, item.y)
  const popup = page.locator('.geo-popup')
  await expect(popup).toBeVisible()
  await expect(popup).toContainText(/OpenStreetMap|Overture Maps/)
  await expect(popup).toContainText(/unverified|unknown/)
  await capture(page, 'vesu-place-popup')
  const name = await popup.getByRole('heading').innerText()
  await popup.getByRole('button', { name: 'Use as destination' }).click()
  await expect(page.getByRole('combobox', { name: 'Enter destination' })).toHaveValue(name)
})
