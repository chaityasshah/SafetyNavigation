import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const preview = new URL(process.env.SAFETYNAV_WEB ?? 'http://127.0.0.1:4207')
if (!['127.0.0.1', 'localhost'].includes(preview.hostname)) throw new Error('Use a loopback preview')
const out = new URL('../../outputs/cinematic-v3/', import.meta.url)
await mkdir(out, { recursive: true })
const browser = await chromium.launch({
  channel: 'msedge',
  args: process.env.SAFETYNAV_GRAPHICS === 'auto' ? [] :
    ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const reviews = []
const positions = [.065, .222, .404, .628, .752, .872, .985, .138, .318, .511, .574, .682, .802, .819, .849, .923]

async function scroll(page, value) {
  await page.evaluate(async t => {
    const stage = document.querySelector('.cinematic-v3')
    scrollTo(0, Math.round((stage.offsetHeight - stage.firstElementChild.clientHeight) * t))
    await new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))
  }, value)
}

try {
  const devices = [['desktop', 1440, 900], ['mobile', 390, 844]].filter(([name]) =>
    !process.env.SAFETYNAV_VIEWPORT || process.env.SAFETYNAV_VIEWPORT === name)
  for (const [device, width, height] of devices) {
    for (let sample = 1; sample <= (process.env.SAFETYNAV_GRAPHICS === 'auto' ? 1 : 3); sample++) {
      const context = await browser.newContext({ viewport: { width, height }, isMobile: device === 'mobile', hasTouch: device === 'mobile', reducedMotion: 'no-preference' })
      await context.route('**/*', route => route.request().url().startsWith(preview.origin + '/') ? route.continue() : route.abort())
      const page = await context.newPage()
      const errors = []
      page.on('pageerror', error => errors.push(error.message))
      page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
      await page.goto(preview.href, { waitUntil: 'domcontentloaded', timeout: 60000 })
      await page.getByRole('link', { name: 'Explore Map' }).waitFor()
      const ctaMs = await page.evaluate(() => Math.round(performance.now()))
      await page.locator('[data-renderer=webgl]').waitFor({ timeout: 60000 })
      const stats = await page.evaluate(async () => {
        await document.fonts.ready
        await new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))
        const entries = [performance.getEntriesByType('navigation')[0], ...performance.getEntriesByType('resource')]
        return {
          cityMs: Math.round(performance.now()),
          encodedBytes: entries.reduce((sum, resource) => sum + resource.encodedBodySize, 0),
          mapRequests: entries.filter(resource => /maplibre|WalkMap|\/api\//.test(resource.name)).length,
          canvasPixels: document.querySelector('canvas').width * document.querySelector('canvas').height,
          graphics: document.querySelector('canvas').dataset.graphics,
        }
      })
      if (sample === 1 && process.env.SAFETYNAV_GRAPHICS !== 'auto') {
        for (const [index, progress] of positions.entries()) {
          await scroll(page, progress)
          await page.screenshot({ path: fileURLToPath(new URL(device + '-' + (index+1) + '.png', out)), timeout: 60000 })
        }
      }
      const motion = await page.evaluate(async () => {
        const stage = document.querySelector('.cinematic-v3')
        const travel = stage.offsetHeight - stage.firstElementChild.clientHeight
        const samples = []
        const submissions = []
        for (let i = 0; i < 22; i++) {
          const start = performance.now()
          scrollTo(0, Math.round(travel * (.12 + i * .024)))
          await new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))
          samples.push(Math.round((performance.now() - start)*100)/100)
          submissions.push(Number(document.querySelector('canvas').dataset.renderMs))
        }
        return { scrollFrameMs: samples, renderSubmissionMs: submissions }
      })
      reviews.push({ device, sample, ctaMs, ...stats, ...motion, errors })
      if (errors.length || stats.mapRequests) throw new Error(JSON.stringify(reviews.at(-1)))
      await context.close()
    }
  }
  if (process.env.SAFETYNAV_RECORD === '1') {
    const frames = new URL('frames/', out)
    await mkdir(frames, { recursive: true })
    const page = await browser.newPage({ viewport: { width: 960, height: 600 }, reducedMotion: 'no-preference' })
    await page.goto(preview.href, { waitUntil: 'domcontentloaded' })
    await page.locator('[data-renderer=webgl]').waitFor({ timeout: 60000 })
    const pauseAt = [.065, .222, .404, .518, .633, .752, .802, .825, .850, .875, .985]
    const forward = [
      ...Array.from({ length: 81 }, (_, i) => i / 80),
      ...pauseAt.flatMap(time => Array(4).fill(time)),
    ].sort((a, b) => a - b)
    const progress = [...forward, ...Array.from({ length: 38 }, (_, i) => 1 - (i + 1) / 38)]
    for (const [i, t] of progress.entries()) {
      await scroll(page, t)
      await page.screenshot({ path: fileURLToPath(new URL('frame-' + String(i).padStart(3, '0') + '.jpg', frames)), quality: 91, timeout: 60000 })
    }
    await page.close()
  }
} finally {
  await browser.close()
}
await writeFile(new URL(process.env.SAFETYNAV_GRAPHICS === 'auto' ? 'performance-auto.json' :
  process.env.SAFETYNAV_VIEWPORT ? 'performance-' + process.env.SAFETYNAV_VIEWPORT + '.json' : 'performance.json', out), JSON.stringify(reviews, null, 2) + '\n')
console.log(JSON.stringify(reviews))
