import { chromium } from 'playwright'
import fs from 'node:fs/promises'
const url = process.argv[2] ?? 'http://127.0.0.1:4191/?area=vesu-expanded'
const tag = process.argv[3] ?? 'before'
const out = process.argv[4] ?? '../outputs/basemap-review'
await fs.mkdir(out, { recursive: true })
const browser = await chromium.launch({ channel:'msedge', args:['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader'] })
const paired = process.env.SAFETYNAV_MAP_SAMPLE === 'paired'
const scenes = paired ? [
 ['west',72.7467,21.1456,15.75], ['east',72.7927,21.1456,15.75],
] : [
 ['jash',72.7697,21.1456,16.35], ['vip-road',72.8038,21.1452,16.25],
 ['vesu-main-road',72.7853,21.1521,16.25], ['magdalla-road',72.7796,21.1535,15.9],
 ['commercial',72.7904,21.1445,16.65], ['residential',72.8050,21.1710,16.4],
 ['outer-boundary',72.771,21.1890,14.1],
]
async function localMap(page) {
 return page.evaluateHandle(() => {
   const el = document.querySelector('[data-testid="map"]')
   const key = Object.keys(el).find(k => k.startsWith('__reactFiber$'))
   for (let node = el[key]; node; node = node.return) {
     for (let hook = node.memoizedState; hook; hook = hook.next) {
       const map = hook.memoizedState?.current
       if (map?.jumpTo && map?.queryRenderedFeatures) return map
     }
   }
   throw new Error('MapLibre reference unavailable')
 })
}
const measurements = []
const online = ['liberty', 'dark', 'positron'].includes(tag) ? tag : null
try {
 for (const [type,viewport] of [['desktop',{width:1440,height:900}],['mobile',{width:390,height:844}]]) {
  if (type === 'mobile' && process.env.SAFETYNAV_MAP_SAMPLE === 'jash') continue
  const page = await browser.newPage({viewport,reducedMotion:'reduce'})
  const requests = []
  page.on('requestfinished', (request) => {
    if (request.url().startsWith('https://tiles.openfreemap.org/')) {
      requests.push(request.sizes().then(({responseBodySize}) => responseBodySize).catch(() => 0))
    }
  })
  const start = performance.now()
  await page.goto(url)
  await page.locator('[data-streets-rendered="true"]').waitFor({timeout:30000})
  const startupMs = Math.round(performance.now()-start)
  const map = await localMap(page)
  let styleMs = null
  if (online) {
    await page.locator('summary[aria-label="Map layers"]').click()
    const styleStart = performance.now()
    await page.getByLabel('Basemap style').selectOption(online)
    await page.locator('[data-basemap="' + online + '"]').waitFor({timeout:17000})
    styleMs = Math.round(performance.now()-styleStart)
    await page.locator('summary[aria-label="Map layers"]').click()
  }
  for (const [name,lon,lat,zoom] of type==='mobile' || process.env.SAFETYNAV_MAP_SAMPLE === 'jash' || (online && online !== 'liberty') ? scenes.slice(0,1) : scenes) {
   const request = page.waitForResponse(r => {
     if (!r.ok() || !r.url().includes('/viewport?')) return false
     const query = new URL(r.url()).searchParams
     const [west, south, east, north] = (query.get('bbox') ?? '').split(',').map(Number)
     return Number(query.get('zoom')) === Math.floor(zoom)
       && west < lon && east > lon && south < lat && north > lat
       && Math.abs((west + east) / 2 - lon) < 0.001
   }, {timeout: 45000})
   const t = performance.now()
   await map.evaluate((map,{lon,lat,zoom})=>map.jumpTo({center:[lon,lat],zoom}),{lon,lat,zoom})
   const response = await request
   await response.finished()
   const viewportData = await response.json()
   await page.waitForTimeout(240)
   await page.locator('[data-streets-rendered="true"]').waitFor({timeout:20000}).catch(() => {})
   await map.evaluate((map) => new Promise((resolve) => {
     if (map.loaded() && map.areTilesLoaded()) resolve()
     else {
       const finish = () => { map.off('idle', finish); resolve() }
       map.once('idle', finish)
       window.setTimeout(finish, 5000)
     }
   }))
   const rendered = await map.evaluate(map => {
      const counts = {}, samples = {};
      for (const f of map.queryRenderedFeatures()) {
       if (!/street-label|landmark-label|place-points|place-clusters|property-label|water.*label|locality-label|ofm.*(name|label|building|water)/.test(f.layer.id)) continue
       counts[f.layer.id] = (counts[f.layer.id] ?? 0) + 1
       const title = f.properties.label ?? f.properties.name ?? f.properties.landmark
       if (title) (samples[f.layer.id] ??= []).push(title)
      }
      const tileNames = {};
      if (map.getSource('ofm-openmaptiles')) {
        for (const sourceLayer of ['poi','place','transportation_name','building','water','waterway']) {
          const rows = map.querySourceFeatures('ofm-openmaptiles',{sourceLayer});
          const named = rows.map(p=>p.properties['name:latin'] ?? p.properties['name:en'] ?? p.properties.name).filter(Boolean);
          tileNames[sourceLayer] = {features:rows.length,names:[...new Set(named)].sort().slice(0,30)};
        }
      }
      return {counts,samples,tileNames}
   })
   measurements.push({type,name,viewport,lon,lat,zoom,startupMs,styleMs,
     viewportRenderSampleMs:Math.round(performance.now()-t-240),
     viewportStreets:viewportData.map.streets.features.length, viewportPlaces:viewportData.places.features.length,
     viewportBuildings:viewportData.map.buildings?.features.length ?? 0, tileRequests:requests.length,
     tileBytes:(await Promise.all(requests)).reduce((a,b)=>a+b,0), ...rendered})
   await page.screenshot({path:out+'/'+tag+'-'+type+'-'+name+'.png'})
  }
  await page.close()
 }
 await fs.writeFile(out+'/'+tag+'.json',JSON.stringify(measurements,null,2))
 console.log(tag,measurements.map(({name,startupMs,counts})=>({name,startupMs,counts})))
} finally { await browser.close() }
