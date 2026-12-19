import { type LayerSpecification, type Map as LibreMap, type StyleSpecification } from 'maplibre-gl'

export const basemaps = { local: 'Local map', liberty: 'Liberty', positron: 'Positron', dark: 'Dark' } as const
export type Basemap = keyof typeof basemaps

const host = 'https://tiles.openfreemap.org'
const localLayers = ['local-background', 'roads-edge', 'roads', 'street-labels', 'water-fill', 'water-lines',
  'water-labels', 'water-area-labels', 'locality-labels']

export function overlayBasemap(map: LibreMap, choice: Exclude<Basemap, 'local'>,
  onState: (state: 'ready' | 'unavailable') => void) {
  const abort = new AbortController()
  const layers: string[] = []
  const sources: string[] = []
  const previousGlyphs = map.getGlyphs()
  let status: 'loading' | 'ready' | 'unavailable' = 'loading'

  const localVisible = (visible: boolean) => {
    for (const id of localLayers) if (map.getLayer(id)) {
      map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none')
    }
  }

  const clear = () => {
    abort.abort()
    window.clearTimeout(timeout)
    map.off('idle', loaded)
    map.off('error', error)
    if (!map.getStyle()) return
    localVisible(true)
    map.setPaintProperty('pilot-fill', 'fill-opacity', 0.38)
    map.setPaintProperty('building-fill', 'fill-color', '#2a3b47')
    map.setPaintProperty('building-fill', 'fill-outline-color', '#425360')
    map.setPaintProperty('building-fill', 'fill-opacity', 0.78)
    for (const id of layers) if (map.getLayer(id)) map.removeLayer(id)
    for (const id of sources) if (map.getSource(id)) map.removeSource(id)
    if (map.getGlyphs() !== previousGlyphs) map.setGlyphs(previousGlyphs)
  }

  const unavailable = () => {
    status = 'unavailable'
    clear()
    onState(status)
  }
  const loaded = () => {
    if (status !== 'loading' || !sources.length || !sources.every((id) => map.isSourceLoaded(id))) return
    status = 'ready'
    window.clearTimeout(timeout)
    localVisible(false)
    map.setPaintProperty('pilot-fill', 'fill-opacity', 0.08)
    map.setPaintProperty('building-fill', 'fill-color', choice === 'dark' ? '#4c5b67' : '#aeb9be')
    map.setPaintProperty('building-fill', 'fill-outline-color', choice === 'dark' ? '#657582' : '#8e9ba1')
    map.setPaintProperty('building-fill', 'fill-opacity', 0.35)
    onState(status)
  }
  const error = (event: { error: Error; sourceId?: string }) => {
    if (event.sourceId?.startsWith('ofm-') || event.error.message.includes(host)) unavailable()
  }
  const timeout = window.setTimeout(unavailable, 15000)

  fetch(host + '/styles/' + choice, { signal: abort.signal, credentials: 'omit', referrerPolicy: 'no-referrer' })
    .then(async (response) => {
      if (!response.ok) throw new Error('OpenFreeMap style unavailable')
      return await response.json() as StyleSpecification
    }).then((remote) => {
      if (abort.signal.aborted) return
      map.on('idle', loaded)
      map.on('error', error)
      // The local inventory owns establishment labels, popups and endpoint selection.
      if (remote.glyphs?.startsWith(host + '/')) map.setGlyphs(remote.glyphs)
      for (const [name, source] of Object.entries(remote.sources)) {
        if (source.type !== 'vector' || !source.url?.startsWith(host + '/')) continue
        const id = 'ofm-' + name
        map.addSource(id, source)
        sources.push(id)
      }
      if (!sources.length) throw new Error('OpenFreeMap vector source unavailable')
      for (const layer of remote.layers) {
        if ('source-layer' in layer && ['poi', 'housenumber'].includes(layer['source-layer'] ?? '')) continue
        if ('source' in layer && !sources.includes('ofm-' + layer.source)) continue
        let next = { ...layer, id: 'ofm-' + layer.id } as LayerSpecification
        if ('source' in next && next.source) next = { ...next, source: 'ofm-' + next.source }
        if (next.type === 'symbol') {
          if (!next.layout?.['text-field']) continue
          // Keep remote road and locality text. No external sprite requests are needed.
          next = { ...next, layout: Object.fromEntries(Object.entries(next.layout)
            .filter(([key]) => !key.startsWith('icon-'))) }
        }
        map.addLayer(next, 'pilot-fill')
        layers.push(next.id)
      }
    }).catch(() => { if (!abort.signal.aborted) unavailable() })
  return clear
}
