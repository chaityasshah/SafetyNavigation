import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'

const base = new URL(process.env.SAFETYNAV_WEB ?? 'http://127.0.0.1:4210/')
if (!['127.0.0.1', 'localhost'].includes(base.hostname)) throw new Error('Use a local preview')
const out = new URL('../../outputs/cinematic-g3/', import.meta.url)
await mkdir(out, { recursive: true })
const browser = await chromium.launch({ channel: 'msedge' })
const positions = [['opening',0],['street',23],['transform',35],['shortest',46],['route-discovery',63],
  ['exploded',76],['reassembly',83],['pareto',96],['results',109],['product',121]]
const results = []
try {
  for (const [device, width, height] of [['desktop',1440,900],['mobile',390,844]]) {
    const context = await browser.newContext({ viewport: { width,height }, reducedMotion:'no-preference' })
    const page = await context.newPage()
    const errors = []
    const external = []
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
    page.on('request', request => {
      if (!request.url().startsWith(base.origin) && !request.url().startsWith('data:')) external.push(request.url())
    })
    await page.goto(base.href, { waitUntil:'domcontentloaded' })
    await page.getByRole('link',{ name:'Explore Map',exact:true }).waitFor()
    const ctaMs = await page.evaluate(() => Math.round(performance.now()))
    await page.locator('[data-ready=true]').waitFor()
    const startup = await page.evaluate(async () => {
      await document.fonts.ready
      await Promise.all([...document.images].map(img => img.decode().catch(() => {})))
      const entries = [performance.getEntriesByType('navigation')[0],...performance.getEntriesByType('resource')]
      return { sceneReadyMs:Math.round(performance.now()), encodedBytes:entries.reduce((n,r)=>n+r.encodedBodySize,0),
        plannerRequests:entries.filter(r=>/maplibre|WalkMap|\/api\//.test(r.name)).length }
    })
    for (const [name, unit] of positions) {
      await page.evaluate(u => scrollTo(0, u / 121 * (document.documentElement.scrollHeight - innerHeight)), unit)
      await page.waitForFunction(u => Math.abs(Number(document.querySelector('[data-ready=true]').dataset.unit)-u)<.3,unit)
      await page.screenshot({path:fileURLToPath(new URL(device+'-'+name+'.png',out))})
    }
    const frames = await page.evaluate(async () => {
      const duration = 3200, travel = document.documentElement.scrollHeight - innerHeight
      const start = performance.now(), frameTimes = []
      let last = start
      while (last - start < duration) {
        const now = await new Promise(resolve => requestAnimationFrame(resolve))
        frameTimes.push(now-last)
        scrollTo(0, travel * Math.max(0, 1 - (now-start)/duration))
        last = now
      }
      return frameTimes.sort((a,b)=>a-b)
    })
    const pct = q => +frames[Math.floor((frames.length-1)*q)].toFixed(2)
    const result = {device,ctaMs,...startup,frameP50Ms:pct(.5),frameP95Ms:pct(.95),frames:frames.length,errors,external}
    results.push(result)
    await context.close()
  }
  await writeFile(new URL('measurements.json',out),JSON.stringify(results,null,2))
  if (process.env.SAFETYNAV_RECORD === '1') {
    const context = await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'no-preference',
      recordVideo:{dir:fileURLToPath(out),size:{width:1280,height:800}}})
    const page = await context.newPage()
    await page.goto(base.href)
    await page.locator('[data-ready=true]').waitFor()
    await page.evaluate(async () => {
      const travel = document.documentElement.scrollHeight - innerHeight
      await document.fonts.ready
      await Promise.all([...document.images].map(image=>image.decode().catch(()=>{})))
      const pause = ms => new Promise(resolve=>setTimeout(resolve,ms))
      const play = async reverse => {
        const start = performance.now(), duration = reverse ? 14000 : 28000
        let elapsed = 0
        while (elapsed < duration) {
          const now = await new Promise(resolve=>requestAnimationFrame(resolve))
          elapsed = now-start
          const t = Math.min(1,elapsed/duration)
          scrollTo(0, travel*(reverse?1-t:t))
        }
        await pause(1500)
      }
      await pause(1100)
      await play(false)
      await play(true)
    })
    const video = page.video()
    await context.close()
    await video.saveAs(fileURLToPath(new URL('forward-reverse.webm',out)))
  }
} finally { await browser.close() }
await writeFile(new URL('measurements.json',out),JSON.stringify(results,null,2))
console.log(JSON.stringify(results))
