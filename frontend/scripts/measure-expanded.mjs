import { chromium } from 'playwright'

const url = new URL(process.argv[2] ?? 'http://127.0.0.1:4190/')
url.searchParams.set('area', 'vesu-expanded')
const browser = await chromium.launch({ channel: 'msedge', args: [
  '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
] })
const samples = []
async function transfer(page) {
  return page.evaluate(() => {
    const entries = [...performance.getEntriesByType('navigation'), ...performance.getEntriesByType('resource')]
    const total = entries.reduce((bytes, entry) => bytes + entry.transferSize, 0)
    const viewport = entries.filter((entry) => entry.name.includes('/viewport?'))
    return {
      total,
      viewportBytes: viewport.reduce((bytes, entry) => bytes + entry.encodedBodySize, 0),
      viewportRequests: viewport.length,
      rasterRequests: entries.filter((entry) => entry.name.includes('/layers/') && entry.name.endsWith('.png')).length,
    }
  })
}
try {
  for (const [type, viewport] of [['desktop', { width: 1440, height: 900 }], ['mobile', { width: 390, height: 844 }]]) {
    for (let repetition = 0; repetition < 3; repetition++) {
      const context = await browser.newContext({ viewport, reducedMotion: 'reduce' })
      try {
        const page = await context.newPage()
        const start = performance.now()
        await page.goto(url.href, { waitUntil: 'domcontentloaded' })
        await page.getByTestId('map').locator('canvas').waitFor()
        await page.waitForFunction(() => document.querySelector('[data-testid="map"]')?.dataset.streetsRendered === 'true')
        const mapReadyMs = Math.round(performance.now() - start)
        const initial = await transfer(page)
        const response = page.waitForResponse((r) => r.url().includes('/viewport?'))
        const interaction = performance.now()
        await page.getByRole('button', { name: 'Zoom in' }).click()
        if (!(await response).ok()) throw new Error('Viewport reload failed')
        const interactionMs = Math.round(performance.now() - interaction)
        const afterZoom = await transfer(page)
        samples.push({ type, mapReadyMs, interactionMs, initial, afterZoom })
      } finally {
        await context.close()
      }
    }
  }
  console.log(JSON.stringify(samples, null, 2))
} finally {
  await browser.close()
}
