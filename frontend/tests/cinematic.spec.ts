import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'

const city = JSON.parse(readFileSync('public/cinematic/vesu-f037.json', 'utf8'))
const film = '.cinematic-g3[data-motion=scroll]'

async function scrollToProgress(page: import('@playwright/test').Page, progress: number) {
  await page.evaluate(t => scrollTo(0, t * (document.documentElement.scrollHeight - innerHeight)), progress)
  await expect.poll(async () => Math.abs(Number(await page.locator(film).getAttribute('data-unit')) - progress * 121), {
    timeout: 25000,
  }).toBeLessThan(.85)
}

test('opening offers keyboard launch and leaves the planner runtime lazy', async ({ page }) => {
  const requested: string[] = []
  page.on('request', request => requested.push(request.url()))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'SafetyNavigation', exact: true })).toBeVisible()
  const cta = page.getByRole('link', { name: 'Explore Map', exact: true })
  await expect(cta).toHaveAttribute('href', '/map')
  expect(requested.some(url => /\/api\/|maplibre|WalkMap/.test(url))).toBe(false)
  const viewport = page.waitForResponse(r => r.url().includes('/areas/vesu-expanded/viewport?') && r.ok())
  await cta.focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/map$/)
  await viewport
  await expect(page.getByRole('heading', { name: 'Plan your walk' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
})

test('scrubbing reveals the same route geometries and reverses their stroke progress', async ({ page }) => {
  test.setTimeout(100_000)
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator(film)).toHaveAttribute('data-ready', 'true')
  await expect(page.locator('#ch')).toHaveCount(0)
  await expect(page.locator('#plates img')).toHaveCount(4)
  for (const filename of ['city.webp', 'street.webp', 'foreground-left.webp', 'foreground-right.webp']) {
    await expect(page.locator('#plates img[src$="/' + filename + '"]')).toHaveJSProperty('naturalWidth', 1920)
  }
  await expect(page.locator('#cap')).toHaveText('Illustrative nighttime environment. Lighting is unverified.')
  for (const [i, id] of ['rb', 'rp'].entries()) {
    const route = city.routes[i]
    const expected = 'M' + route.coordinates.map((p: number[]) => p.join(' ')).join('L')
    await expect(page.locator('#' + id)).toHaveAttribute('d', expected)
  }
  expect(city.routes[0].coordinates[0]).toEqual(city.routes[1].coordinates[0])
  expect(city.routes[0].coordinates.at(-1)).toEqual(city.routes[1].coordinates.at(-1))
  await scrollToProgress(page, 46 / 121)
  const rose = page.locator('#rp')
  const blue = page.locator('#rb')
  expect(parseFloat(await rose.evaluate(el => getComputedStyle(el).strokeDashoffset))).toBeCloseTo(1, 2)
  const first = parseFloat(await blue.evaluate(el => getComputedStyle(el).strokeDashoffset))
  expect(first).toBeGreaterThan(0)
  expect(first).toBeLessThan(1)
  const forwardUnit = Number(await page.locator(film).getAttribute('data-unit'))
  expect(first).toBeCloseTo((49 - forwardUnit) / 11, 1)
  await scrollToProgress(page, 63 / 121)
  await expect(page.getByRole('heading', { name: 'Same streets. Different surroundings.' })).toBeVisible()
  await expect(page.locator('#cap')).toHaveText('Mapped establishments may be closed or inaccessible.')
  const progress = await page.locator('#pb i').evaluate(el => new DOMMatrix(getComputedStyle(el).transform).d)
  expect(progress).toBeCloseTo(63 / 121, 1)
  await expect(page.locator('#t3')).toContainText('+174 m')
  await expect(page.locator('#t3')).toContainText('+63.8 pp')
  await expect(page.locator('#t3')).toContainText('+9.1 pp')
  expect(parseFloat(await rose.evaluate(el => getComputedStyle(el).strokeDashoffset))).toBeCloseTo(0, 2)
  await scrollToProgress(page, 76 / 121)
  await expect(page.getByRole('heading', { name: 'Many sources. One graph.' })).toBeVisible()
  expect(await page.locator('.atlas-graph').evaluate(el => getComputedStyle(el).transform)).not.toBe('none')
  await scrollToProgress(page, 46 / 121)
  const reverseUnit = Number(await page.locator(film).getAttribute('data-unit'))
  const reverseOffset = parseFloat(await blue.evaluate(el => getComputedStyle(el).strokeDashoffset))
  expect(reverseOffset).toBeCloseTo((49 - reverseUnit) / 11, 1)
  expect(Math.abs(reverseOffset - first)).toBeLessThan(.15)
  expect(parseFloat(await rose.evaluate(el => getComputedStyle(el).strokeDashoffset))).toBeCloseTo(1, 2)
  await scrollToProgress(page, 1)
  const launch = page.getByRole('link', { name: 'Launch Map' })
  await expect(launch).toBeVisible()
  await expect(launch).toHaveAttribute('href', '/map')
  const viewport = page.waitForResponse(r => r.url().includes('/areas/vesu-expanded/viewport?') && r.ok())
  await launch.click()
  await viewport
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
})

test('reduced motion exposes the mapped data without activating the scroll animation', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/?demo=home')
  const story = page.locator('.cinematic-g3[data-motion=reduce]')
  await expect(story).toBeVisible()
  await expect(page.getByRole('img', { name: 'Actual F037 road network, buildings and evaluated walking routes' }).first()).toBeVisible()
  expect(await page.evaluate(() => performance.getEntriesByType('resource').some(entry => /maplibre|WalkMap/.test(entry.name)))).toBe(false)
  const launch = page.getByRole('link', { name: 'Launch Map' })
  await launch.scrollIntoViewIfNeeded()
  await expect(launch).toBeInViewport()
  await expect(launch).toHaveAttribute('href', '/map?demo=home')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await launch.click()
  await expect(page).toHaveURL(/\/map\?demo=home$/)
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
})

test('legacy expanded-area bookmark opens the real planner with its parameters', async ({ page }) => {
  await page.goto('/?area=vesu-expanded&view=walk#trip')
  await expect(page).toHaveURL(/\/map\?area=vesu-expanded&view=walk#trip$/)
  await expect(page.getByRole('heading', { name: 'Plan your walk' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'Pilot area' })).toHaveValue('vesu-expanded')
})

test('short portrait renders the route trade-offs and finale without horizontal overflow', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.setViewportSize({ width: 390, height: 650 })
  await page.goto('/')
  await expect(page.locator(film)).toHaveAttribute('data-ready', 'true')
  await expect(page.locator('#ch')).toHaveCount(0)
  await scrollToProgress(page, 63 / 121)
  for (const name of ['start', 'end']) {
    await expect(page.locator('#mi [data-pin=' + name + ']')).toBeInViewport({ ratio: .995 })
  }
  await expect(page.getByText('Near mapped establishments', { exact: true })).toBeInViewport()
  const routeBottom = await page.locator('#rb,#rp').evaluateAll(paths =>
    Math.max(...paths.map(path => path.getBoundingClientRect().bottom)))
  const comparisonTop = await page.locator('#t3').evaluate(panel => panel.getBoundingClientRect().top)
  expect(routeBottom).toBeLessThan(comparisonTop)
  await scrollToProgress(page, 1)
  await expect(page.getByRole('link', { name: 'Launch Map' })).toBeInViewport()
  await expect(page.locator('#pm svg')).toBeInViewport()
  expect(await page.locator('#pm').evaluate(panel => panel.getBoundingClientRect().height)).toBeGreaterThan(50)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test('failed atlas request preserves immediate map navigation and states the limitation', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.route('**/cinematic/vesu-f037.json', route => route.abort())
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Map preview unavailable' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Explore Map' }).first()).toHaveAttribute('href', '/map')
})
