import { chromium } from '@playwright/test'

const url = process.argv[2] ?? 'http://127.0.0.1:4185/'
const browser = await chromium.launch({
  channel: 'msedge',
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  const samples = []
  for (let sample = 0; sample < 6; sample++) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })
    try {
      const page = await context.newPage()
      await page.addInitScript(() => {
        const observe = () => {
          const observer = new MutationObserver(() => {
            if (document.querySelector('.trip-panel input')) {
              performance.mark('planner')
              observer.disconnect()
            }
          })
          observer.observe(document.documentElement, { subtree: true, childList: true })
        }
        if (document.documentElement) observe()
        else addEventListener('DOMContentLoaded', observe, { once: true })
      })
      await page.goto(url, { waitUntil: 'commit' })
      await page.getByTestId('map').waitFor({ state: 'visible' })
      await page.waitForFunction(() => document.querySelector('[data-streets-rendered="true"]'))
      samples.push(await page.evaluate(() => ({
        planner: Math.round(performance.getEntriesByName('planner')[0]?.startTime ?? 0),
        map: Math.round(performance.now()),
        script: performance.getEntriesByType('resource')
          .filter((resource) => resource.initiatorType === 'script' || resource.name.endsWith('.js'))
          .reduce((total, resource) => total + resource.decodedBodySize, 0),
      })))
    } finally {
      await context.close()
    }
  }
  console.log(JSON.stringify(samples))
} finally {
  await browser.close()
}
