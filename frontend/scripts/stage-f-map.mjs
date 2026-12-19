import { mkdir, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright'

const preview = process.env.SAFETYNAV_WEB ?? 'http://127.0.0.1:4195'
if (!['127.0.0.1', 'localhost'].includes(new URL(preview).hostname)) {
  throw new Error('Run startup measurements with a local preview')
}
const stage = process.env.SAFETYNAV_MAP_BENCHMARK_STAGE ?? 'stage-f'
if (!['stage-f', 'stage-g2', 'stage-g4'].includes(stage)) throw new Error('Unknown map benchmark stage')
const folder = new URL(`../../outputs/${stage}/`, import.meta.url)
await mkdir(folder, { recursive: true })
const samples = []
const browser = await chromium.launch({
  channel: 'msedge',
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  for (const [device, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]]) {
    for (let run = 1; run <= 5; run++) {
      const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' })
      const page = await context.newPage()
      const requests = []
      const local = new URL(preview).origin
      await page.route('**/*', route => {
        if (route.request().url().startsWith(local + '/')) return route.continue()
        return route.abort()
      })
      page.on('requestfinished', request => requests.push(request.sizes()))
      const start = performance.now()
      await page.goto(preview + '/?area=vesu-expanded', { waitUntil: 'domcontentloaded' })
      await page.getByRole('heading', { name: 'Plan your walk' }).waitFor()
      const plannerMs = Math.round(performance.now() - start)
      await page.locator('[data-streets-rendered="true"]').waitFor({ timeout: 45000 })
      const streetsMs = Math.round(performance.now() - start)
      const sizes = await Promise.all(requests)
      const responseBodyBytes = sizes.reduce((sum, result) => sum + result.responseBodySize, 0)
      const row = { device, run, plannerMs, streetsMs, responseBodyBytes, requests: sizes.length }
      samples.push(row)
      console.log(row)
      await context.close()
    }
  }
} finally {
  await browser.close()
}
await writeFile(new URL('map.json', folder), JSON.stringify(samples, null, 2) + '\n')
