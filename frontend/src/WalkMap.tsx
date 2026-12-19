import 'maplibre-gl/dist/maplibre-gl.css'
import { Crosshair, MapPin, Maximize, Minus, Plus } from 'lucide-react'
import maplibregl, { type ExpressionSpecification, type GeoJSONSource, type Map as LibreMap, type Popup, type StyleSpecification } from 'maplibre-gl'
import type { Feature, Geometry } from 'geojson'
import { useEffect, useRef, useState } from 'react'
import type { Area, Comparison, Context, EndpointKey, GeographicLayers, MapData, Place, PlaceAccess, PlaceInventory, Position, RasterId, SegmentLayer, TripEndpoint } from './api'
import { EXPANDED_AREA, fetchSegments, fetchViewport, publicExamples } from './api'
import { MapLayersControl } from './MapLayersControl'
import { basemaps, overlayBasemap, type Basemap } from './basemap'
import { clusterStyle, contextStyles, emptyFeatures, geographyClick } from './map-geography'
import { registerMapSymbols, mapPlaceSymbols, roadLabelLayer } from './map-symbols'
import { iconKey } from './PlaceIcon'
import { placeGroup, placeGroups, type PlaceGroup } from './place-search'
import { hasAdjustment } from './endpoint-access'
import { minutes } from './duration'

type Props = {
  areaId: string
  area: Area | null
  context: Context | null
  data: MapData | null
  places: PlaceInventory | null
  layers: GeographicLayers | null
  focusPoint: Position | null
  preview: Place | null
  onPlace: (key: EndpointKey, place: Place) => void
  picking: EndpointKey | null
  onPoint: (point: Position) => void
  endpoints: Record<EndpointKey, TripEndpoint | null>
  comparison: Comparison | null
  originalComparison: Comparison | null
  access: Record<EndpointKey, PlaceAccess | null>
  selected: string | null
  onSelect: (id: string) => void
}

const feature = (geometry: Geometry, properties = {}): Feature => ({ type: 'Feature', geometry, properties })
const collection = (features: Feature[] = []) => ({ type: 'FeatureCollection' as const, features })
const major: ExpressionSpecification = ['match', ['get', 'highway'], ['primary', 'secondary', 'tertiary', 'trunk', 'motorway'], true, false]

const style: StyleSpecification = {
  version: 8,
  transition: { duration: 180, delay: 0 },
  sources: {
    ...Object.fromEntries(['boundary', 'buildings', 'water', 'waterways', 'streets', 'routes', 'snaps', 'segment_context', 'imagery', 'street-labels', 'original-route', 'place-offset']
      .map((id) => [id, { type: 'geojson', data: collection() }])),
    landmarks: { type: 'geojson', data: collection() },
    places: { type: 'geojson', data: collection(), cluster: true, clusterRadius: 24, clusterMaxZoom: 14, clusterMinPoints: 4 },
  },
  layers: [
    { id: 'local-background', type: 'background', paint: { 'background-color': '#152232' } },
    { id: 'pilot-fill', type: 'fill', source: 'boundary', paint: { 'fill-color': '#172332', 'fill-opacity': 0.38 } },
    { id: 'water-fill', type: 'fill', source: 'water', paint: {
      'fill-color': '#224868', 'fill-outline-color': '#427a9c',
    } },
    { id: 'water-lines', type: 'line', source: 'waterways', paint: {
      'line-color': '#3e799e', 'line-width': ['interpolate', ['linear'], ['zoom'], 12, 1, 17, 3.4],
    } },
    { id: 'building-fill', type: 'fill', source: 'buildings', paint: {
      'fill-color': '#2a3b47', 'fill-outline-color': '#425360', 'fill-opacity': 0.78,
    } },
    { id: 'roads-edge', type: 'line', source: 'streets', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: {
      'line-color': '#141d29', 'line-width': ['interpolate', ['linear'], ['zoom'], 13, 1, 17, ['case', major, 12, 6]],
    } },
    { id: 'roads', type: 'line', source: 'streets', layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: {
      'line-color': ['case', major, '#7791a5', '#44596b'],
      'line-width': ['interpolate', ['linear'], ['zoom'], 13, 0.55, 17, ['case', major, 8, 3.4]],
    } },
    { id: 'pilot-outline', type: 'line', source: 'boundary', paint: {
      'line-color': '#60bdd6', 'line-width': 1.2, 'line-dasharray': [4, 4], 'line-opacity': 0.62,
    } },
    ...contextStyles,
    { id: 'place-footprint', type: 'line', source: 'place-offset',
      filter: ['==', ['geometry-type'], 'Polygon'],
      paint: { 'line-color': '#e2b576', 'line-width': 2, 'line-dasharray': [3, 2] } },
    { id: 'original-walk', type: 'line', source: 'original-route',
      paint: { 'line-color': '#b8aeb0', 'line-width': 3, 'line-dasharray': [3, 2] } },
    { id: 'place-offset-line', type: 'line', source: 'place-offset',
      filter: ['==', ['geometry-type'], 'LineString'],
      paint: { 'line-color': '#e2b576', 'line-width': 1.5, 'line-dasharray': [1, 2] } },
    { id: 'snap-lines', type: 'line', source: 'snaps', filter: ['==', ['geometry-type'], 'LineString'],
      paint: { 'line-color': '#cedae7', 'line-dasharray': [2, 2], 'line-width': 2 } },
    { id: 'route-hit', type: 'line', source: 'routes',
      layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#fff', 'line-width': 19, 'line-opacity': 0 } },
    { id: 'route-case', type: 'line', source: 'routes',
      layout: { 'line-cap': 'round', 'line-join': 'round', 'line-sort-key': ['get', 'priority'] },
      paint: { 'line-color': '#111722', 'line-width': ['case', ['get', 'active'], 9, 6] } },
    { id: 'route-stroke', type: 'line', source: 'routes',
      layout: { 'line-cap': 'round', 'line-join': 'round', 'line-sort-key': ['get', 'priority'] },
      paint: { 'line-color': ['get', 'color'], 'line-width': ['case', ['get', 'active'], 5.5, 3.5],
        'line-opacity': ['case', ['get', 'active'], 1, 0.72] } },
    { id: 'water-labels', type: 'symbol', source: 'waterways', minzoom: 13, filter: ['has', 'name'],
      layout: { 'symbol-placement': 'line-center', 'icon-image': ['concat', 'water:', ['get', 'name']],
        'icon-rotation-alignment': 'map', 'icon-keep-upright': true } },
    { id: 'water-area-labels', type: 'symbol', source: 'water', minzoom: 12, filter: ['has', 'name'],
      layout: { 'icon-image': ['concat', 'water:', ['get', 'name']], 'icon-padding': 6 } },
    ...clusterStyle,
    ...mapPlaceSymbols,
    roadLabelLayer,
    { id: 'snap-dots', type: 'circle', source: 'snaps', filter: ['==', ['geometry-type'], 'Point'], paint: {
      'circle-radius': 4, 'circle-color': '#f4f6f8', 'circle-stroke-color': '#0a0a0a', 'circle-stroke-width': 1.5,
    } },
  ],
}

function source(map: LibreMap, id: string, data: ReturnType<typeof collection>) {
  map.getSource<GeoJSONSource>(id)?.setData(data)
}

function padding() {
  return window.matchMedia('(max-width: 720px)').matches
    ? { left: 34, right: 63, top: 176, bottom: 48 }
    : { left: 460, right: 165, top: 77, bottom: 78 }
}

function labelNearEndpoint(position: Position, endpoints: Record<EndpointKey, TripEndpoint | null>) {
  const longitudeScale = Math.cos(position[1] * Math.PI / 180)
  return Object.values(endpoints).some((endpoint) => endpoint && Math.hypot(
    (endpoint.position[0] - position[0]) * longitudeScale,
    endpoint.position[1] - position[1],
  ) * 111_320 < 65)
}

function fit(map: LibreMap, points: Position[], duration?: number) {
  if (!points.length) return
  const bounds = new maplibregl.LngLatBounds()
  points.forEach((point) => bounds.extend(point))
  map.fitBounds(bounds, { padding: padding(), maxZoom: 17.2,
    duration: duration ?? (window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 380) })
}

export function WalkMap(props: Props) {
  const container = useRef<HTMLDivElement>(null)
  const map = useRef<LibreMap | null>(null)
  const current = useRef(props)
  const viewportPlaces = useRef<PlaceInventory | null>(null)
  const markers = useRef<maplibregl.Marker[]>([])
  const popup = useRef<Popup | null>(null)
  const [basemap, setBasemap] = useState<Basemap>('local')
  const [online, setOnline] = useState<'idle' | 'loading' | 'ready' | 'unavailable'>('idle')
  const [ready, setReady] = useState(false)
  const [mounted, setMounted] = useState(false)
  const [viewport, setViewport] = useState<Awaited<ReturnType<typeof fetchViewport>> | null>(null)
  const [error, setError] = useState(false)
  const [buildings, showBuildings] = useState(true)
  const [boundary, showBoundary] = useState(true)
  const [groups, setGroups] = useState<PlaceGroup[]>(Object.keys(placeGroups) as PlaceGroup[])
  const [raster, setRaster] = useState<RasterId | null>(null)
  const [opacity, setOpacity] = useState(0.68)
  const [contextVisible, setContextVisible] = useState(false)
  const [imagery, setImagery] = useState(false)
  const [layerError, setLayerError] = useState<string | null>(null)
  useEffect(() => { current.current = props }, [props])

  useEffect(() => {
    if (!container.current) return
    let instance: LibreMap
    try {
      instance = new maplibregl.Map({
        container: container.current, style, center: [72.777, 21.151], zoom: 15.5,
        attributionControl: false, maxZoom: 20, minZoom: 10, pitchWithRotate: false,
        dragRotate: false, touchPitch: false, renderWorldCopies: false,
      })
    } catch {
      setError(true)
      return
    }
    map.current = instance
    setMounted(true)
    registerMapSymbols(instance)
    instance.addControl(new maplibregl.ScaleControl({ maxWidth: 88, unit: 'metric' }), 'bottom-left')
    instance.getCanvas().setAttribute('aria-label', 'Walking map. Use arrow keys to move the map.')
    instance.once('load', () => setReady(true))
    instance.on('click', (event) => {
      const latest = current.current
      if (latest.picking) {
        latest.onPoint([event.lngLat.lng, event.lngLat.lat])
        return
      }
      if (!instance.getLayer('route-hit')) return
      popup.current?.remove()
      popup.current = geographyClick(instance, event, (latest.areaId === EXPANDED_AREA ? viewportPlaces.current : latest.places)?.features ?? [], latest.onPlace, (ids) => {
        const id = ids.find((candidate) => candidate !== latest.selected) ?? ids[0]
        if (id) latest.onSelect(id)
      }) ?? null
    })
    const observer = new ResizeObserver(() => instance.resize())
    observer.observe(container.current)
    return () => {
      observer.disconnect()
      popup.current?.remove()
      instance.remove()
      map.current = null
    }
  }, [])

  useEffect(() => {
    if (!ready || !map.current || basemap === 'local') return
    return overlayBasemap(map.current, basemap, setOnline)
  }, [basemap, ready])

  function changeBasemap(next: Basemap) {
    if (next === basemap) return
    setOnline(next === 'local' ? 'idle' : 'loading')
    setBasemap(next)
  }

  const { area, areaId, context, comparison, originalComparison, access, selected, endpoints, picking, onSelect, layers, focusPoint } = props
  const bounded = areaId === EXPANDED_AREA
  const includeSegmentContext = contextVisible && Boolean(layers?.segment_context)
  const data = bounded ? viewport?.map : props.data
  const places = bounded ? viewport?.places ?? null : props.places
  useEffect(() => { viewportPlaces.current = places }, [places])
  useEffect(() => {
    if (!mounted || !map.current || !area || !context) return
    const b = context.boundary
    const points = b.type === 'Polygon' ? b.coordinates.flat() : b.coordinates.flat(2)
    const example = publicExamples[area.area_id]
    const mobile = window.matchMedia('(max-width: 720px)').matches
    fit(map.current, mobile && example ? [example.origin.position, example.destination.position] : points, 0)
  }, [mounted, area, context])

  useEffect(() => {
    if (!mounted || !bounded || !area || !context || !map.current) return
    const instance = map.current
    let active: AbortController | undefined
    let pending: number | undefined
    const load = () => {
      active?.abort()
      const controller = new AbortController()
      active = controller
      const bounds = instance.getBounds()
      fetchViewport(areaId, [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()],
        Math.floor(instance.getZoom()), buildings, includeSegmentContext, controller.signal)
        .then((next) => {
          if (!controller.signal.aborted) { setViewport(next); setLayerError(null) }
        }).catch(() => {
          if (!controller.signal.aborted) setLayerError('The expanded viewport could not be loaded.')
        })
    }
    const refresh = () => {
      active?.abort()
      window.clearTimeout(pending)
      pending = window.setTimeout(load, 80)
    }
    instance.on('moveend', refresh)
    load()
    return () => { window.clearTimeout(pending); active?.abort(); instance.off('moveend', refresh) }
  }, [area, areaId, bounded, buildings, context, includeSegmentContext, mounted])

  useEffect(() => {
    popup.current?.remove()
    popup.current = null
    setRaster(null)
    setViewport(null)
    setContextVisible(false)
    setImagery(false)
    setLayerError(null)
  }, [areaId])

  useEffect(() => {
    if (!ready || !map.current) return
    source(map.current, 'boundary', collection(context ? [feature(context.boundary)] : []))
  }, [ready, context])

  useEffect(() => {
    if (!ready || !map.current || !container.current) return
    const instance = map.current
    const element = container.current
    element.dataset.streetsRendered = 'false'
    source(instance, 'streets', data?.streets ?? collection())
    source(instance, 'water', collection(data?.water?.features.map((item) => feature(item.geometry, item.properties)) ?? []))
    source(instance, 'waterways', data?.waterways ?? collection())
    const named = new Map<string, { segment: NonNullable<typeof data>['streets']['features'][number]; size: number; priority: number }>()
    for (const segment of data?.streets.features ?? []) {
      const { name_en, name_gu, name: mappedName, highway } = segment.properties
      const name = name_en || mappedName || name_gu
      const priority = ['motorway', 'trunk', 'primary'].includes(highway) ? 0
        : ['secondary', 'tertiary'].includes(highway) ? 1 : 2
      if (!name || (instance.getZoom() < 15 && priority === 2)) continue
      const points = segment.geometry.coordinates
      const size = points.slice(1).reduce((sum, [x, y], i) =>
        sum + Math.hypot(x - points[i][0], y - points[i][1]), 0)
      const key = name.toLocaleLowerCase()
      const previous = named.get(key)
      if (!previous || priority < previous.priority || (priority === previous.priority && size > previous.size)) {
        named.set(key, { segment, size, priority })
      }
    }
    source(instance, 'street-labels', collection([...named.values()].map(({ segment, priority }) => feature(segment.geometry, {
      name: segment.properties.name_en || segment.properties.name || segment.properties.name_gu, priority,
      label: [...new Set([segment.properties.name_en ?? segment.properties.name, segment.properties.name_gu].filter(Boolean))].join(' \u00b7 '),
    }))))
    source(instance, 'buildings', collection(data?.buildings?.features.map((building) => feature(building.geometry)) ?? []))
    const markRendered = () => { element.dataset.streetsRendered = String(Boolean(data?.streets.features.length)) }
    instance.once('idle', markRendered)
    return () => { instance.off('idle', markRendered) }
  }, [data, ready])

  useEffect(() => {
    if (!ready || !map.current) return
    for (const [id, visible] of [['building-fill', buildings], ['pilot-outline', boundary],
      ['pilot-fill', boundary]] as const) {
      map.current.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none')
    }
  }, [ready, buildings, boundary])

  useEffect(() => {
    if (!ready || !map.current) return
    const selectedPlaces = places?.features.filter((place) =>
      place.properties.map_visible !== false && groups.includes(placeGroup(place.properties.category))) ?? []
    const features = selectedPlaces.filter((place) => place.properties.name).map((place) => feature(place.geometry, {
      entity_id: place.properties.entity_id, group: placeGroup(place.properties.category),
      icon: iconKey(place.properties.category),
      tier: ['neighbourhood', 'hospital', 'police', 'school', 'college', 'landmark'].includes(place.properties.category) ? 0
        : ['residential', 'named_property', 'building', 'commercial_complex', 'supermarket', 'pharmacy',
          'transit', 'public_facility'].includes(place.properties.category) ? 1 : 2,
      category: place.properties.category,
      ...(!labelNearEndpoint(place.geometry.coordinates, endpoints) && {
        label: [place.properties.name, place.properties.aliases?.find((alias) => /[\u0a80-\u0aff]/u.test(alias)
          && alias !== place.properties.name)].filter(Boolean).join(' \u00b7 '),
      }),
    }))
    source(map.current, 'landmarks', collection(features.filter((item) => item.properties?.tier !== 2)))
    source(map.current, 'places', collection(features.filter((item) => item.properties?.tier === 2)))
  }, [ready, endpoints, groups, places])

  const rasterData = raster ? layers?.rasters?.[raster] : undefined
  useEffect(() => {
    if (!ready || !map.current || !raster || !rasterData || !areaId) return
    const instance = map.current
    const rasterId = 'satellite-overlay'
    instance.addSource(rasterId, {
      type: 'image', url: '/api/v1/areas/' + encodeURIComponent(areaId) + '/layers/' + raster + '.png',
      coordinates: rasterData.coordinates,
    })
    instance.addLayer({ id: rasterId, source: rasterId, type: 'raster',
      paint: { 'raster-fade-duration': 0, 'raster-resampling': 'nearest' } }, 'roads-edge')
    const element = container.current
    const markRendered = () => { if (element) element.dataset.rasterRendered = raster }
    instance.once('idle', markRendered)
    return () => {
      instance.off('idle', markRendered)
      if (instance.getLayer(rasterId)) instance.removeLayer(rasterId)
      if (instance.getSource(rasterId)) instance.removeSource(rasterId)
      if (element) delete element.dataset.rasterRendered
    }
  }, [areaId, raster, rasterData, ready])

  useEffect(() => {
    if (map.current?.getLayer('satellite-overlay')) {
      map.current.setPaintProperty('satellite-overlay', 'raster-opacity', opacity)
    }
  }, [opacity, ready, raster, rasterData])

  const showContext = contextVisible && Boolean(layers?.segment_context)
  const showImagery = imagery && Boolean(layers?.imagery)
  useEffect(() => {
    if (!ready || !map.current || bounded) return
    const instance = map.current
    const controller = new AbortController()
    const chosen: [SegmentLayer, boolean][] = [['segment_context', showContext], ['imagery', showImagery]]
    const element = container.current
    for (const [layer, enabled] of chosen) {
      const target = instance.getSource<GeoJSONSource>(layer)
      target?.setData(emptyFeatures)
      if (element) element.removeAttribute('data-' + layer.replace('_', '-') + '-rendered')
      if (!enabled) continue
      fetchSegments(areaId, layer, controller.signal).then((data) => {
        if (!controller.signal.aborted) {
          target?.setData(data)
          instance.once('idle', () => {
            if (!controller.signal.aborted && element) element.setAttribute('data-' + layer.replace('_', '-') + '-rendered', 'true')
          })
        }
      }).catch(() => {
        if (!controller.signal.aborted) setLayerError('A segment layer could not be loaded from the local API.')
      })
    }
    return () => controller.abort()
  }, [areaId, bounded, showContext, showImagery, ready])

  useEffect(() => {
    if (!bounded || !ready || !map.current) return
    const data = showContext ? viewport?.segment_context : null
    map.current.getSource<GeoJSONSource>('segment_context')?.setData(data ?? emptyFeatures)
    if (container.current) container.current.dataset.segmentContextRendered = String(Boolean(data?.features.length))
  }, [bounded, ready, showContext, viewport])

  useEffect(() => {
    if (!ready || !map.current || !focusPoint) return
    const mobile = window.matchMedia('(max-width: 720px)').matches
    map.current.easeTo({ center: focusPoint, zoom: Math.max(16, map.current.getZoom()),
      offset: mobile ? [0, 77] : [130, 0],
      duration: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 320 })
  }, [ready, focusPoint])

  useEffect(() => {
    if (!ready || !map.current) return
    const instance = map.current
    const element = container.current
    if (element) element.dataset.routesRendered = 'false'
    const routes = comparison?.routes.filter((route) => route.geometry.type === 'LineString') ?? []
    source(instance, 'routes', collection(routes.map((route, i) => feature(route.geometry, {
      id: route.route_id, active: route.route_id === selected, priority: route.route_id === selected ? 3 : i,
      color: ['#36c5ed', '#ff5cab', '#c5adff'][i],
    }))))
    const historical = originalComparison?.routes[0]?.geometry
    source(instance, 'original-route', collection(historical?.type === 'LineString' ? [feature(historical)] : []))
    const snaps: Feature[] = []
    const offsets: Feature[] = []
    for (const kind of ['origin', 'destination'] as const) {
      const endpoint = endpoints[kind]
      const outline = access[kind]?.footprint
      if (outline && (picking === kind || hasAdjustment(endpoint))) offsets.push(feature(outline))
      if (endpoint?.place && hasAdjustment(endpoint)) {
        offsets.push(feature({ type: 'LineString', coordinates: [endpoint.place.position, endpoint.position] }))
      }
      const point = comparison?.[kind]
      if (point?.snapped && (point.snap_distance_m ?? 0) > 0.15) {
        snaps.push(feature({ type: 'Point', coordinates: point.snapped }))
        snaps.push(feature({ type: 'LineString', coordinates: [point.original, point.snapped] }))
      }
    }
    source(instance, 'snaps', collection(snaps))
    source(instance, 'place-offset', collection(offsets))
    markers.current.forEach((marker) => marker.remove())
    const pins: maplibregl.Marker[] = []
    for (const kind of ['origin', 'destination'] as const) {
      const point = endpoints[kind]
      if (!point) continue
      const element = document.createElement('div')
      element.className = 'map-pin ' + kind
      element.textContent = hasAdjustment(point)
        ? (kind === 'origin' ? 'Start ' : 'Destination ') +
          (point.method === 'reported_road' ? 'approach' : point.method === 'mapped_access_path' ? 'access point' : 'entrance')
        : point.label === 'Selected on map' ? (kind === 'origin' ? 'Origin' : 'Destination') : point.label
      if (point.place && hasAdjustment(point)) {
        const reference = document.createElement('div')
        reference.className = 'map-pin reference-pin'
        reference.textContent = point.label + ' Â· place point'
        reference.setAttribute('aria-label', 'Original mapped place point for ' + point.label)
        pins.push(new maplibregl.Marker({ element: reference, anchor: 'bottom', offset: [0, -12] })
          .setLngLat(point.place.position).addTo(instance))
      }
      pins.push(new maplibregl.Marker({ element, anchor: kind === 'origin' ? 'top' : 'bottom', offset: [0, kind === 'origin' ? 12 : -12] }).setLngLat(point.position).addTo(instance))
    }
    for (const [i, route] of routes.entries()) {
      if (route.geometry.type !== 'LineString') continue
      const coords = route.geometry.coordinates
      const active = route.route_id === selected
      const element = document.createElement('button')
      element.type = 'button'
      element.className = 'map-duration marker-' + i
      element.textContent = minutes(route.duration_min)
      element.setAttribute('aria-pressed', String(active))
      element.setAttribute('aria-label', 'Select ' + minutes(route.duration_min) + ' route on map')
      element.onclick = (event) => { event.stopPropagation(); onSelect(route.route_id) }
      const point = coords[Math.floor(coords.length * (i === 0 ? 0.44 : 0.58))]
      const mobile = window.matchMedia('(max-width: 720px)').matches
      const offset: [number, number] = [16, i === 0 || mobile ? -16 : 14]
      pins.push(new maplibregl.Marker({ element, offset }).setLngLat(point).addTo(instance))
    }
    markers.current = pins
    const markRendered = () => { if (element) element.dataset.routesRendered = String(routes.length > 0) }
    instance.once('idle', markRendered)
    return () => {
      instance.off('idle', markRendered)
      pins.forEach((marker) => marker.remove())
    }
  }, [comparison, originalComparison, selected, endpoints, access, picking, ready, onSelect])

  useEffect(() => {
    if (!ready || !map.current || !comparison) return
    const points = [...comparison.routes, ...(originalComparison?.routes.slice(0, 1) ?? [])]
      .flatMap((route) => route.geometry.type === 'LineString' ? route.geometry.coordinates : [])
    for (const endpoint of Object.values(endpoints)) {
      if (endpoint?.place && hasAdjustment(endpoint)) points.push(endpoint.place.position)
    }
    fit(map.current, points)
  }, [comparison, originalComparison, endpoints, ready])

  const preview = props.preview
  useEffect(() => {
    if (!preview || !ready || !map.current) return
    const pin = document.createElement('div')
    pin.className = 'map-pin reference-pin'
    pin.textContent = preview.properties.name ?? 'Mapped place'
    pin.setAttribute('aria-label', 'Map preview for ' + pin.textContent)
    const marker = new maplibregl.Marker({ element: pin, anchor: 'bottom' })
      .setLngLat(preview.geometry.coordinates).addTo(map.current)
    return () => { marker.remove() }
  }, [preview, ready])

  function fitSelection() {
    if (!map.current) return
    const route = comparison?.routes.find((item) => item.route_id === selected)
    if (route?.geometry.type === 'LineString') fit(map.current, route.geometry.coordinates)
    else {
      const b = context?.boundary
      const points = b?.type === 'Polygon' ? b.coordinates.flat() : b?.coordinates.flat(2)
      if (points) fit(map.current, points)
    }
  }

  function pickCenter() {
    const center = map.current?.getCenter()
    if (center) props.onPoint([center.lng, center.lat])
  }

  return <section className={'walk-map' + (picking ? ' is-picking' : '')} aria-label="Pilot walking map">
    <div ref={container} className="map-canvas" data-testid="map" data-basemap={online === 'ready' ? basemap : 'local'} />
    {error && <p className="map-error" role="alert">The map needs a browser with WebGL. You can still compare the example walk.</p>}
    {picking && <div className="pick-instruction" role="status"><MapPin size={15} />
      Choose your {picking}{endpoints[picking]?.place ? ' entrance' : ''} on the map <button type="button" onClick={pickCenter}>Use map centre</button>
    </div>}
    {ready && <div className="map-zoom" aria-label="Map controls">
      <button type="button" aria-label="Zoom in" title="Zoom in" onClick={() => map.current?.zoomIn()}><Plus size={18} /></button>
      <button type="button" aria-label="Zoom out" title="Zoom out" onClick={() => map.current?.zoomOut()}><Minus size={18} /></button>
      <button type="button" aria-label="Fit selected route or pilot" title="Fit map" onClick={fitSelection}>
        {comparison ? <Maximize size={17} /> : <Crosshair size={17} />}
      </button>
    </div>}
    <MapLayersControl basemap={basemap} onBasemap={changeBasemap}
      basemapNotice={online === 'unavailable' ? 'OpenFreeMap unavailable. Showing the local map.'
        : online === 'loading' ? 'Loading ' + basemaps[basemap] + '\u2026' : null} places={places} groups={groups} onGroup={(group) =>
      setGroups((values) => values.includes(group) ? values.filter((item) => item !== group) : [...values, group])}
      buildings={buildings} hasBuildings={Boolean(data?.buildings) || (bounded && Boolean(layers?.rasters?.landcover))} onBuildings={showBuildings}
      boundary={boundary} onBoundary={showBoundary} layers={layers} raster={raster} onRaster={setRaster}
      onReset={() => {
        changeBasemap('local')
        setGroups(Object.keys(placeGroups) as PlaceGroup[])
        showBuildings(true)
        showBoundary(true)
        setRaster(null)
        setOpacity(0.68)
        setContextVisible(false)
        setImagery(false)
        setLayerError(null)
      }}
      opacity={opacity} onOpacity={setOpacity} imagery={imagery} error={layerError}
      onImagery={(value) => { setLayerError(null); setImagery(value) }}
      contextVisible={contextVisible} onContext={(value) => { setLayerError(null); setContextVisible(value) }} />
    {bounded && viewport?.truncated && !picking && <p className="map-density" role="status">Zoom in for more map detail.</p>}
    <div className="attribution">
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">&copy; OpenStreetMap contributors</a>
      {' · '}<a href="/data/" aria-label="Data download and licences">Data &amp; licences</a>
      {online === 'ready' && <> &middot; <a href="https://openfreemap.org/" target="_blank" rel="noreferrer">OpenFreeMap</a>
        {' \u00b7 '}<a href="https://openmaptiles.org/" target="_blank" rel="noreferrer">&copy; OpenMapTiles</a></>}
      {groups.length > 0 && places?.features.some((place) => place.properties.sources.includes('overture')) &&
        <> &middot; <a href="https://docs.overturemaps.org/attribution/" target="_blank" rel="noreferrer">Overture Maps</a></>}
      {groups.length > 0 && places?.features.some((place) => place.properties.sources.includes('alltheplaces')) &&
        <> &middot; <a href="https://alltheplaces.xyz/" target="_blank" rel="noreferrer">AllThePlaces (CC0)</a></>}
      {groups.length > 0 && places?.features.some((place) => place.properties.sources.includes('foursquare')) &&
        <> &middot; <a href="https://docs.foursquare.com/data-products/docs/fsq-places-open-source" target="_blank" rel="noreferrer">Foursquare (Apache 2.0)</a></>}
      {imagery && <> &middot; <a href="https://www.mapillary.com/" target="_blank" rel="noreferrer">Mapillary &middot; ODbL</a></>}
      {rasterData && <> &middot; <a href={rasterData.url} target="_blank" rel="noreferrer">{raster === 'viirs' ? 'EOG VIIRS' : 'Google & WRI'}</a></>}
      {buildings && data?.buildings && <> &middot; <a href="https://sites.research.google/open-buildings/" target="_blank" rel="noreferrer">Google Open Buildings</a>{' '}
        <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a></>}
    </div>
  </section>
}
