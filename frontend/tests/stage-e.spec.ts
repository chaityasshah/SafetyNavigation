import { expect, test, type Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import type { Comparison, Position } from '../src/api'

const west: readonly Position[] = [[72.7645632, 21.1835811], [72.7683053, 21.1884215]]

async function pickJunction(page: Page, label: string, point: Position) {
  const pick = page.getByRole('button', { name: label })
  if (await pick.getAttribute('aria-pressed') !== 'true') await pick.click()
  await expect(pick).toHaveAttribute('aria-pressed', 'true')
  const pixel = await page.getByTestId('map').evaluate((element, position) => {
    const host = element as HTMLElement & Record<string, unknown>
    const key = Object.keys(host).find((k) => k.startsWith('__reactFiber$'))
    if (!key) throw new Error('Map reference unavailable')
    type Hook = { memoizedState?: { current?: import('maplibre-gl').Map }; next?: Hook }
    type Fiber = { memoizedState?: Hook; return?: Fiber }
    for (let node = host[key] as Fiber | undefined; node; node = node.return) {
      for (let hook = node.memoizedState; hook; hook = hook.next) {
        const map = hook.memoizedState?.current
        if (!map?.jumpTo || !map?.project) continue
        map.jumpTo({ center: position, zoom: 16 })
        const p = map.project(position)
        const rect = host.getBoundingClientRect()
        return { x: rect.left + p.x, y: rect.top + p.y }
      }
    }
    throw new Error('Map instance unavailable')
  }, point)
  await page.mouse.click(pixel.x, pixel.y)
}

test('Stage E renders a real western trade-off and clears it when the detour changes', async ({ page }) => {
  const health = await page.request.get('/api/v1/health')
  test.skip(!(await health.json()).ready_areas?.includes('vesu-expanded'), 'Expanded API disabled')
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/map')
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
  await expect(page.getByTestId('map')).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30000 })
  await pickJunction(page, 'Choose start on map', west[0])
  await pickJunction(page, 'Choose end on map', west[1])

  const search = async () => {
    const pending = page.waitForResponse((r) => r.url().endsWith('/routes/compare'))
    await page.getByRole('button', { name: 'Find Routes' }).click()
    const response = await pending
    expect(response.ok()).toBeTruthy()
    expect(response.headers()['cache-control']).toBe('no-store')
    return await response.json() as Comparison
  }
  await expect(page.getByRole('button', { name: 'Find Routes' })).toBeEnabled()
  const result = await search()
  expect(result.context_status).toBe('offered')
  expect(result.illumination_winner).toBeNull()
  await expect(page.locator('.route-card').first()).toContainText('Fastest Route')
  const alternative = page.getByRole('button', { name: /Mapped trade-off/ })
  await expect(alternative).toContainText(/main roads \+/)
  await expect(alternative).toContainText(/near mapped venues/i)
  await expect(alternative).toContainText(/m.*detour/i)
  await alternative.click()
  await expect(alternative).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByLabel('Selected route evidence')).toContainText('Lighting unknown')
  await mkdir('../outputs/stage-e', { recursive: true })
  await page.screenshot({ path: '../outputs/stage-e/west-route.png', animations: 'disabled' })

  await page.locator('#detour').focus()
  await page.keyboard.press('Home')
  await expect(page.locator('.route-card')).toHaveCount(0)
  const shortestOnly = await search()
  expect(shortestOnly.context_status).not.toBe('offered')
  await expect(page.getByRole('button', { name: /Mapped trade-off/ })).toHaveCount(0)
})


test('default expanded planner routes between eastern Stage F junctions', async ({ page }) => {
  const health = await page.request.get('/api/v1/health')
  expect((await health.json()).ready_areas).toContain('vesu-expanded')
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/map')
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
  await expect(page.getByTestId('map')).toHaveAttribute('data-streets-rendered', 'true', { timeout: 30_000 })
  // F050 public junctions from the frozen Stage F evaluation fixture.
  await pickJunction(page, 'Choose start on map', [72.801414, 21.1515253])
  await pickJunction(page, 'Choose end on map', [72.7970941, 21.1570498])
  const pending = page.waitForResponse(r => r.url().endsWith('/routes/compare'))
  await page.getByRole('button', { name: 'Find Routes' }).click()
  const response = await pending
  expect(response.ok()).toBeTruthy()
  expect(response.request().postDataJSON().area_id).toBe('vesu-expanded')
  const comparison: Comparison = await response.json()
  // Browser clicks may shift the snapped endpoints by a few metres.
  expect(Math.abs(comparison.routes[0].distance_m - 1179.371340632746)).toBeLessThan(5)
  expect(comparison.illumination_winner).toBeNull()
  await expect(page.getByTestId('map')).toHaveAttribute('data-routes-rendered', 'true')
  await mkdir('../outputs/stage-g3.1', { recursive: true })
  await page.screenshot({ path: '../outputs/stage-g3.1/east-route.png' })
})
