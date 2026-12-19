import { expect, test, type Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import type { Comparison, Position } from '../src/api'

const output = resolve('../outputs/phase8')
const comparePath = '/api/v1/routes/compare'
const cards = (page: Page) => page.locator('.route-card')

async function open(page: Page) {
  await page.goto('/map?area=vesu')
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeEnabled()
  // These snapshots and expected distances use the original public benchmark pair.
  const original = page.getByLabel('Start access').getByRole('button', { name: 'Use original place point' })
  if (await original.isVisible()) await original.click()
  await expect(page.getByRole('button', { name: 'Zoom in' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Google Open Buildings', exact: true })).toBeVisible()
  await expect(page.getByTestId('map')).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30_000 })
  await page.evaluate(() => document.fonts.ready)
}

async function search(page: Page) {
  const result = page.waitForResponse((r) => r.url().endsWith(comparePath) && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Find Routes' }).click()
  return result
}

function latitudeY(lat: number) {
  return -Math.asinh(Math.tan(lat * Math.PI / 180)) * 180 / Math.PI
}

async function clickDifferentRoute(page: Page, result: Comparison) {
  const from = await page.locator('.map-pin.origin').boundingBox()
  const to = await page.locator('.map-pin.destination').boundingBox()
  if (!from || !to) throw new Error('Both markers must be visible')
  const scale = (to.x + to.width / 2 - from.x - from.width / 2)
    / (result.destination.original[0] - result.origin.original[0])
  const project = ([lon, lat]: Position) => [
    from.x + from.width / 2 + scale * (lon - result.origin.original[0]),
    from.y - 12 + scale * (latitudeY(lat) - latitudeY(result.origin.original[1])),
  ]
  const [base, alternative] = result.routes
  if (base.geometry.type !== 'LineString' || alternative.geometry.type !== 'LineString') throw new Error('Expected two lines')
  const basePoints = base.geometry.coordinates.map(project)
  const candidates = alternative.geometry.coordinates.map(project)
    .filter(([x, y]) => x > 410 && x < 1190 && y > 115 && y < 840)
    .map(([x, y]) => ({ x, y, separation: Math.min(...basePoints.map(([a, b]) => Math.hypot(x - a, y - b))) }))
    .sort((a, b) => b.separation - a.separation)
  expect(candidates[0].separation).toBeGreaterThan(20)
  await page.mouse.click(candidates[0].x, candidates[0].y)
}

test('Vesu desktop compares real options, merges objectives and selects from the map', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const posts: string[] = []
  const external: string[] = []
  const local = new URL(process.env.SAFETYNAV_WEB ?? 'http://127.0.0.1:5173').origin
  page.on('request', (request) => {
    if (request.url().endsWith(comparePath)) posts.push(request.method())
    if (!request.url().startsWith(local + '/') && !/^(blob:|data:)/.test(request.url())) external.push(new URL(request.url()).origin)
  })
  await open(page)
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByLabel('Selected route evidence')).toHaveCount(0)
  await expect(page.locator('.map-duration')).toHaveCount(0)
  expect(posts).toEqual([])
  await mkdir(output, { recursive: true })
  await page.screenshot({ path: resolve(output, 'desktop-before.png'), animations: 'disabled' })
  const response = await search(page)
  expect(response.ok()).toBeTruthy()
  expect(response.headers()['cache-control']).toBe('no-store')
  expect(response.request().postDataJSON()).toMatchObject({
    area_id: 'vesu', scenario: 'evening', max_detour_pct: 30, automatic_options: true,
  })
  const payload: Comparison = await response.json()
  expect(payload.routes[0].distance_m).toBeCloseTo(1054.59, 2)
  await expect(cards(page)).toHaveCount(2)
  await expect(cards(page).first()).toHaveAttribute('aria-pressed', 'true')
  await expect(cards(page).first()).toContainText('Fewest Turns')
  await expect(cards(page).nth(1)).toContainText('Main-road Alternative')
  await expect(page.getByRole('heading', { name: 'Lighting unknown' })).toBeVisible()
  await expect(page.locator('.map-duration[aria-pressed="true"]')).toBeVisible()
  await expect(page.getByTestId('map')).toHaveAttribute('data-routes-rendered', 'true')
  await page.screenshot({ path: resolve(output, 'desktop-routes.png'), animations: 'disabled' })
  await clickDifferentRoute(page, payload)
  await expect(cards(page).nth(1)).toHaveAttribute('aria-pressed', 'true')
  await cards(page).first().click()
  await expect(cards(page).first()).toHaveAttribute('aria-pressed', 'true')
  await page.getByText('Evidence details', { exact: true }).click()
  await expect(page.getByText('Longest unsupported stretch')).toBeVisible()
  await page.getByRole('button', { name: 'Late Night' }).click()
  await expect(cards(page)).toHaveCount(0)
  await expect(page.locator('.map-duration')).toHaveCount(0)
  expect(posts).toEqual(['POST'])
  expect(external).toEqual([])
})

test('mobile bottom sheet renders real results for both pilots', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await expect(cards(page)).toHaveCount(0)
  await mkdir(output, { recursive: true })
  await page.screenshot({ path: resolve(output, 'mobile-before.png'), animations: 'disabled' })
  await search(page)
  await expect(cards(page)).toHaveCount(2)
  await expect(cards(page).nth(1)).toBeInViewport()
  await expect(page.getByTestId('map')).toHaveAttribute('data-routes-rendered', 'true')
  await page.screenshot({ path: resolve(output, 'mobile-routes.png'), animations: 'disabled' })
  await page.getByRole('combobox', { name: 'Pilot area' }).selectOption('vidyavihar')
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: 'Enter starting location' })).toHaveValue('Mapped junction A')
  const response = await search(page)
  expect(response.request().postDataJSON().area_id).toBe('vidyavihar')
  const payload: Comparison = await response.json()
  expect(payload.routes[0].distance_m).toBeCloseTo(943.55, 2)
  await expect(cards(page)).toHaveCount(1)
  await expect(page.getByText(/Only one route qualified/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Lighting unknown' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test('invalidates an in-flight response and accepts a newer request', async ({ page }) => {
  await open(page)
  let release!: () => void
  const hold = new Promise<void>((resolve) => { release = resolve })
  await page.route('**' + comparePath, async (route) => {
    if (route.request().postDataJSON().scenario !== 'evening') return route.continue()
    const response = await route.fetch()
    await hold
    await route.fulfill({ response }).catch(() => { /* The browser already aborted the request. */ })
  }, { times: 1 })
  await page.getByRole('button', { name: 'Find Routes' }).click()
  await expect(page.getByRole('button', { name: 'Finding routes…' })).toBeDisabled()
  await page.getByRole('button', { name: 'Late Night' }).click()
  await expect(cards(page)).toHaveCount(0)
  const response = await search(page)
  expect(response.request().postDataJSON().scenario).toBe('late_night')
  await expect(cards(page)).toHaveCount(2)
  release()
  await expect(page.locator('.settings-toggle')).toContainText('Late Night')
  await expect(cards(page)).toHaveCount(2)
  await page.getByRole('button', { name: 'Clear origin' }).click()
  await expect(cards(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Use map centre' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Choose start on map' }).click()
  await page.getByRole('button', { name: 'Use map centre' }).click()
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeEnabled()
})

test('reports an unavailable backend and an invalid comparison response', async ({ page }) => {
  await page.route('**/api/v1/areas', (route) => route.abort('failed'))
  await page.goto('/map?area=vesu')
  await expect(page.getByRole('alert')).toContainText('Could not reach the backend')
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeDisabled()
  await page.unroute('**/api/v1/areas')
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeEnabled()
  await page.route('**' + comparePath, (route) => route.fulfill({ json: { routes: [{ geometry: null }] } }), { times: 1 })
  await search(page)
  await expect(page.getByRole('alert')).toContainText('invalid response')
  await expect(cards(page)).toHaveCount(0)
})
