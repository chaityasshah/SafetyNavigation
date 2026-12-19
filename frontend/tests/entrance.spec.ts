import { expect, test } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import type { Comparison } from '../src/api'

test('Reliance Market preserves the property point when the start is adjusted', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/map?area=vesu')
  const end = page.getByRole('combobox', { name: 'Enter destination' })
  await end.fill('Jash Residency')
  await page.getByRole('option', { name: /^Jash Residency/ }).click()
  const startAccess = page.getByLabel('Start access')
  await expect(startAccess).toContainText(/Long snap, 60 m|Approximate approach on reported access road/)
  if (await startAccess.getByRole('button', { name: 'Use original place point' }).isVisible()) {
    await startAccess.getByRole('button', { name: 'Use original place point' }).click()
  }
  await expect(startAccess).toContainText('Long snap, 60 m')
  await expect(page.getByLabel('Destination access')).toContainText('Approximate place point')

  const nextRoute = () => page.waitForResponse((r) => r.url().endsWith('/routes/compare') && r.request().method() === 'POST')
  const originalSearch = nextRoute()
  await page.getByRole('button', { name: 'Find Routes' }).click()
  const before: Comparison = await (await originalSearch).json()
  expect(before.routes[0].distance_m).toBeCloseTo(1027.45, 1)

  await page.getByRole('button', { name: 'Choose start on map' }).click()
  await expect(page.getByText(/Choose your origin entrance on the map/)).toBeVisible()
  const startPin = await page.locator('.map-pin.origin').boundingBox()
  const endPin = await page.locator('.map-pin.destination').boundingBox()
  if (!startPin || !endPin) throw new Error('Expected both public comparison markers')
  const unroll = (lat: number) => -Math.asinh(Math.tan(lat * Math.PI / 180)) * 180 / Math.PI
  const startX = startPin.x + startPin.width / 2
  const endX = endPin.x + endPin.width / 2
  const scale = (endX - startX) / (before.destination.original[0] - before.origin.original[0])
  // Reproducing the OSM graph projection of the published Overture point is a control,
  // with no assumption that it is the pedestrian entrance.
  const control = [72.77344420064695, 21.148925786172917]
  const x = startX + scale * (control[0] - before.origin.original[0])
  const y = startPin.y - 12 + scale * (unroll(control[1]) - unroll(before.origin.original[1]))
  await page.mouse.click(x, y)

  const captured = page.getByRole('textbox', { name: 'Captured start coordinates' })
  await expect(captured).toBeVisible()
  await expect(page.getByLabel('Original mapped place point for Reliance Market')).toHaveCount(1)
  await expect(page.getByRole('combobox', { name: 'Enter starting location' })).toHaveValue('Reliance Market')
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download entrance review draft' }).click()
  const draftPath = await (await download).path()
  const { readFile } = await import('node:fs/promises')
  const draft = JSON.parse(await readFile(draftPath, 'utf-8'))
  expect(draft.verification_status).toBe('pending_review')
  expect(draft.original_position).toEqual(before.origin.original)
  expect(draft.source_records).toContain('osm:way/522284438')

  const afterRequest = nextRoute()
  await page.getByRole('button', { name: 'Find Routes' }).click()
  const after: Comparison = await (await afterRequest).json()
  expect(after.origin.original).toEqual(draft.entrance_position)
  expect(after.routes[0].distance_m).toBeLessThan(730)
  const replayRequest = nextRoute()
  await page.getByRole('button', { name: 'Compare with original place points' }).click()
  const replay: Comparison = await (await replayRequest).json()
  expect(replay.routes[0].distance_m).toEqual(before.routes[0].distance_m)
  await expect(page.getByLabel('Original endpoint comparison')).toContainText('1027 m')
  const output = resolve('../outputs/entrance-review')
  await mkdir(output, { recursive: true })
  await page.screenshot({ path: resolve(output, 'southern-road-control.png'), animations: 'disabled' })
})
