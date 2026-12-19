import type { LayerSpecification, Map as LibreMap } from 'maplibre-gl'
import type { IconKey } from './PlaceIcon'
import { placeGroups, type PlaceGroup } from './place-search'

const paths: Record<IconKey, string> = {
  shop: 'M4 8h16l1 13H3z M8 9V6a4 4 0 0 1 8 0v3',
  food: 'M4 6h13v6a6 6 0 0 1-6 6H10a6 6 0 0 1-6-6z M17 7h2a2.5 2.5 0 0 1 0 5h-2 M3 21h17',
  hospital: 'M4 21V5h16v16z M9 8v7m6-7v7m-6-4h6',
  pharmacy: 'M9 3h6v6h6v6h-6v6H9v-6H3V9h6z',
  police: 'M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6z',
  fuel: 'M4 21V4h10v17 M6 7h6v5H6z M14 12h2l1 5a2 2 0 0 0 4 0v-7l-3-4',
  transit: 'M5 15V6a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3z M5 10h14 M9 18l-3 3 M15 18l3 3 M9 14h0 M15 14h0',
  residential: 'M3 21h18 M6 21V7l8-4v18 M14 10h4v11 M9 10h2 M9 14h2 M9 18h2',
  street: 'M5 19l3-14 M19 19L16 5 M12 5v3m0 3v3m0 3v3',
  education: 'M2 9l10-5 10 5-10 5z M6 11v6c4 3 8 3 12 0v-6 M22 9v7',
  landmark: 'M3 8l9-5 9 5z M5 20h14 M7 11v6m5-6v6m5-6v6',
  pin: 'M12 22S5 15 5 10a7 7 0 1 1 14 0c0 5-7 12-7 12z M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
}

function canvas(width: number, height: number) {
  const el = document.createElement('canvas')
  el.width = Math.ceil(width * 2)
  el.height = height * 2
  const ctx = el.getContext('2d')
  if (ctx) ctx.scale(2, 2)
  return ctx
}

function add(map: LibreMap, id: string, ctx: CanvasRenderingContext2D) {
  map.addImage(id, ctx.getImageData(0, 0, ctx.canvas.width, ctx.canvas.height), { pixelRatio: 2 })
}

export function registerMapSymbols(map: LibreMap) {
  map.on('styleimagemissing', ({ id }) => {
    if (map.hasImage(id)) return
    if (id.startsWith('poi:') || id.startsWith('tag:')) {
      const [type, group, key, ...parts] = id.split(':') as [string, PlaceGroup, IconKey, ...string[]]
      const label = type === 'tag' ? parts.join(':') : ''
      const text = label.length > 47 ? label.slice(0, 46).trimEnd() + '…' : label
      const glyph = paths[key]
      const color = placeGroups[group]?.color
      const font = '650 12px Inter, Nirmala UI, sans-serif'
      const ruler = canvas(1, 1)
      if (!ruler) return
      ruler.font = font
      const ctx = canvas(text ? 30 + ruler.measureText(text).width : 22, 22)
      if (!ctx || !glyph || !color) return
      ctx.beginPath()
      ctx.arc(11, 11, 9.5, 0, 2 * Math.PI)
      ctx.fillStyle = '#142432'
      ctx.strokeStyle = color
      ctx.lineWidth = 1.2
      ctx.fill()
      ctx.stroke()
      ctx.save()
      ctx.translate(4, 4)
      ctx.scale(14 / 24, 14 / 24)
      ctx.lineWidth = 2.25
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'
      ctx.stroke(new Path2D(glyph))
      ctx.restore()
      if (text) {
        ctx.font = font
        ctx.textBaseline = 'middle'
        ctx.lineJoin = 'round'
        ctx.lineWidth = 4
        ctx.strokeStyle = '#142232'
        ctx.fillStyle = '#f4f6f8'
        ctx.strokeText(text, 24, 11)
        ctx.fillText(text, 24, 11)
      }
      add(map, id, ctx)
      return
    }
    const type = id.split(':', 1)[0]
    if (!['cluster', 'street', 'landmark', 'water', 'locality'].includes(type)) return
    const label = id.slice(type.length + 1)
    if (!label || label.length > 120) return
    const font = type === 'locality' ? '750 15px Inter, Nirmala UI, sans-serif'
      : '650 11px Inter, Nirmala UI, sans-serif'
    const ruler = canvas(1, 1)
    if (!ruler) return
    ruler.font = font
    const width = Math.ceil(ruler.measureText(label).width) + 9
    const ctx = canvas(width, 19)
    if (!ctx) return
    ctx.font = font
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    if (type !== 'cluster') {
      ctx.lineWidth = 3.5
      ctx.strokeStyle = '#101925'
      ctx.lineJoin = 'round'
      ctx.strokeText(label, width / 2, 9.5)
    }
    ctx.fillStyle = type === 'water' ? '#a1d7f1' : type === 'street' ? '#e1e9f2' : '#f4f6f8'
    ctx.fillText(label, width / 2, 9.5)
    add(map, id, ctx)
  })
}

export const roadLabelLayer: LayerSpecification = {
  id: 'street-labels', source: 'street-labels', type: 'symbol', minzoom: 13,
  layout: {
    'symbol-placement': 'line', 'symbol-spacing': 360, 'symbol-sort-key': ['get', 'priority'],
    'icon-image': ['concat', 'street:', ['get', 'label']],
    'icon-rotation-alignment': 'map', 'icon-keep-upright': true, 'icon-padding': 9,
  },
}

function placeSymbols(id: string, source: string, minzoom: number, filter: import('maplibre-gl').FilterSpecification): LayerSpecification {
  return { id, source, type: 'symbol', minzoom, filter, layout: {
    'symbol-sort-key': ['get', 'tier'],
    'icon-image': ['concat', ['case', ['has', 'label'], 'tag:', 'poi:'], ['get', 'group'],
      ':', ['get', 'icon'], ':', ['coalesce', ['get', 'label'], '']],
    'icon-anchor': 'left', 'icon-offset': [-11, 0], 'icon-padding': 4,
    'icon-size': ['interpolate', ['linear'], ['zoom'], 12, 0.83, 17, 1],
  } }
}

export const mapPlaceSymbols: LayerSpecification[] = [
  { id: 'cluster-counts', type: 'symbol', source: 'places', minzoom: 13, maxzoom: 15,
    filter: ['all', ['has', 'point_count'], ['>=', ['get', 'point_count'], 4]], layout: {
      'icon-image': ['concat', 'cluster:', ['to-string', ['get', 'point_count']]],
      'icon-allow-overlap': true,
    } },
  placeSymbols('place-points', 'places', 15, ['!', ['has', 'point_count']]),
  placeSymbols('property-labels', 'landmarks', 14, ['==', ['get', 'tier'], 1]),
  placeSymbols('landmark-labels', 'landmarks', 13, ['all', ['==', ['get', 'tier'], 0],
    ['!=', ['get', 'category'], 'neighbourhood']]),
  { id: 'locality-labels', type: 'symbol', source: 'landmarks', minzoom: 12,
    filter: ['all', ['==', ['get', 'category'], 'neighbourhood'], ['has', 'label']],
    layout: { 'icon-image': ['concat', 'locality:', ['get', 'label']], 'icon-padding': 9 } },

]
