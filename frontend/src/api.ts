import type { components } from './api-contract'

type Schemas = components['schemas']
export type Area = Schemas['AreaSummary']
export type Context = Schemas['ContextView']
export const EXPANDED_AREA = 'vesu-expanded'
export type MapData = Schemas['MapView']
export type Place = Schemas['PlaceMapFeature']
export type PlaceInventory = Schemas['PlaceMap']
export type GeographicLayers = Schemas['MapLayers']
export type RasterId = 'viirs' | 'landcover' | 'built' | 'trees'
export type SegmentLayer = 'segment_context' | 'imagery'
export type Segments = Schemas['SegmentCollection']
export type Comparison = Schemas['ComparisonView']
export type Route = Schemas['RouteView']
export type Position = Schemas['CompareRequest']['origin']
export type Scenario = Schemas['CompareRequest']['scenario']
export type PlaceAccess = Schemas['PlaceAccess']
export type EntranceOption = Schemas['EntranceOption']
export type TripEndpoint = {
  position: Position
  label: string
  place?: { id: string; position: Position }
  method?: 'approximate' | 'manual' | EntranceOption['source']
  useOriginal?: boolean
}
export type EndpointKey = 'origin' | 'destination'

const messages: Record<string, string> = {
  unsupported_area: 'This pilot area is unavailable.',
  origin_outside_pilot: 'Choose an origin inside the outlined pilot area.',
  destination_outside_pilot: 'Choose a destination inside the outlined pilot area.',
  origin_snap_failed: 'The origin could not be matched to a walkable street. Try a nearby point.',
  destination_snap_failed: 'The destination could not be matched to a walkable street. Try a nearby point.',
  network_unavailable: 'The walking snapshot for this pilot is unavailable.',
  service_busy: 'The backend is busy. Try Find Routes again in a moment.',
}

const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
const finite = (value: unknown) => typeof value === 'number' && Number.isFinite(value)
const position = (value: unknown) => Array.isArray(value) && value.length === 2 && value.every(finite)
const knownType = (value: unknown, types: string[]) => record(value) && types.includes(String(value.type))
const strings = (value: unknown): value is string[] => Array.isArray(value) && value.every((item) => typeof item === 'string')
const nullableNumber = (value: unknown) => value === null || finite(value)

function endpoint(value: unknown) {
  return record(value) && position(value.original) && (value.snapped === null || position(value.snapped))
    && nullableNumber(value.snap_distance_m)
}

const ratio = (value: unknown) => typeof value === 'number' && value >= 0 && value <= 1
function mappedContext(value: unknown) {
  return value == null || (record(value) && ratio(value.footprint_share)
    && (value.establishment_share === null || ratio(value.establishment_share))
    && nullableNumber(value.longest_mapped_gap_m))
}

function route(value: unknown) {
  if (!record(value) || !record(value.illumination) || !record(value.geometry)) return false
  const e = value.illumination
  const geometry = value.geometry
  return typeof value.route_id === 'string' && finite(value.distance_m) && finite(value.duration_min)
    && mappedContext(value.mapped_context)
    && finite(value.turns) && nullableNumber(value.main_road_share) && nullableNumber(value.detour_pct)
    && ((geometry.type === 'LineString' && Array.isArray(geometry.coordinates) && geometry.coordinates.length >= 2
      && geometry.coordinates.every(position)) || (geometry.type === 'Point' && position(geometry.coordinates)))
    && finite(e.coverage) && finite(e.sufficiency) && nullableNumber(e.score) && position(e.bounds)
    && (e.weakest_bounds === null || position(e.weakest_bounds))
    && (e.weakest_supported === null || (record(e.weakest_supported)
      && ['start_m', 'end_m', 'score'].every((key) => finite((e.weakest_supported as Record<string, unknown>)[key]))))
    && position(e.longest_insufficient) && strings(e.reason_codes) && strings(e.observation_dates)
    && strings(value.gate_failures) && (value.mapped_places === null || (Array.isArray(value.mapped_places)
      && value.mapped_places.every((place: unknown) => record(place) && typeof place.entity_id === 'string'
        && typeof place.category === 'string' && finite(place.distance_m)
        && (place.name === null || typeof place.name === 'string'))))
}

function comparison(value: unknown) {
  return record(value) && Array.isArray(value.routes) && value.routes.length <= 3 && value.routes.every(route)
    && new Set(value.routes.map((item: Route) => item.route_id)).size === value.routes.length
    && endpoint(value.origin) && endpoint(value.destination) && strings(value.attribution)
    && strings(value.reasons) && typeof value.explanation === 'string' && typeof value.search_stop === 'string'
    && typeof value.poi_inventory_note === 'string' && finite(value.candidates_examined)
    && ['already_at_destination', 'no_feasible_mapped_route', 'shortest_only', 'insufficient_evidence',
      'unranked_evidence_comparison', 'better_supported_illumination_route'].includes(String(value.state))
    && (value.context_status == null || ['offered', 'unavailable', 'no_distinct_candidate',
      'outside_comparable_coverage', 'no_material_improvement', 'overlaps_displayed_route'].includes(String(value.context_status)))
    && record(value.option_labels) && Object.values(value.option_labels).every(strings)
    && (!value.routes.some((item: Route) => item.distance_m > 0)
      || (strings(value.option_labels[value.routes[0].route_id])
        && (value.option_labels[value.routes[0].route_id] as string[]).includes('fastest')))
}

async function request<T>(path: string, check: (value: unknown) => boolean, init: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api/v1' + path, { ...init, cache: 'no-store' })
  } catch (error) {
    if (init.signal?.aborted) throw error
    throw new Error('Could not reach the backend. Check the local connection and try again.', { cause: error })
  }
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new Error(response.ok ? 'The backend returned an invalid response.' : 'The backend is unavailable. Start the local API and try again.')
  }
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const code = record(data) && record(data.error) ? String(data.error.code) : ''
    const locationMessage = /outside/.test(code) ? 'Choose both endpoints inside the outlined pilot area.' : undefined
    throw new Error(messages[code] ?? locationMessage ?? (response.status === 422
      ? 'Check the endpoints and walking settings.'
      : 'The backend could not complete the request. Try again.'))
  }
  if (!check(data)) throw new Error('The backend returned an invalid response. Check that both apps use the Phase 7 API.')
  return data as T
}

const collection = (value: unknown) => knownType(value, ['FeatureCollection']) &&
  record(value) && Array.isArray(value.features)

export const fetchAreas = (signal: AbortSignal) => request<Area[]>('/areas',
  (value) => Array.isArray(value) && value.every((area: unknown) => record(area)
    && typeof area.area_id === 'string' && typeof area.name === 'string'
    && position(area.center) && typeof area.available === 'boolean'), { signal })

export const fetchContext = (area: string, signal: AbortSignal) =>
  request<Context>('/areas/' + encodeURIComponent(area) + '/context', (value) => record(value)
    && knownType(value.boundary, ['Polygon', 'MultiPolygon'])
    && (value.mapped_places === null || collection(value.mapped_places)), { signal })

export const fetchMap = (area: string, signal: AbortSignal) =>
  request<MapData>('/areas/' + encodeURIComponent(area) + '/map', (value) => record(value)
    && collection(value.streets) && (value.buildings === null || collection(value.buildings)), { signal })

export const fetchViewport = (area: string, bbox: number[], zoom: number, buildings: boolean, context: boolean, signal: AbortSignal) => {
  const query = new URLSearchParams({ bbox: bbox.map((value) => value.toFixed(5)).join(','),
    zoom: String(zoom), buildings: String(buildings), context: String(context) })
  return request<Schemas['ViewportView']>('/areas/' + encodeURIComponent(area) + '/viewport?' + query,
    (value) => record(value) && record(value.map) && collection(value.map.streets)
      && record(value.places) && collection(value.places) && typeof value.truncated === 'boolean', { signal })
}

export const searchExpandedPlaces = (query: string, signal: AbortSignal) =>
  request<PlaceInventory>('/areas/' + EXPANDED_AREA + '/place-search', collection, {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ query }),
  })

export const fetchPlaces = (area: string, signal: AbortSignal) =>
  request<PlaceInventory>('/areas/' + encodeURIComponent(area) + '/places', (value) => collection(value)
    && record(value) && typeof value.note === 'string'
    && Array.isArray(value.features) && value.features.every((feature: unknown) =>
      record(feature) && record(feature.properties) && typeof feature.properties.category === 'string'
      && strings(feature.properties.sources) && strings(feature.properties.licenses)
      && strings(feature.properties.providers) && record(feature.geometry) && position(feature.geometry.coordinates)
    ), { signal })

const entranceSources: Record<EntranceOption['source'], true> = {
  mapped_entrance: true,
  mapped_access_path: true,
  locally_reviewed: true,
  reported_road: true,
}

const entranceOption = (value: unknown) => record(value) && position(value.position)
  && typeof value.label === 'string' && typeof value.source === 'string'
  && Object.hasOwn(entranceSources, value.source)

export const fetchPlaceAccess = (area: string, id: string, signal: AbortSignal) =>
  request<PlaceAccess>('/areas/' + encodeURIComponent(area) + '/place-access?place_id=' + encodeURIComponent(id),
    (value) => record(value) && strings(value.source_records) && nullableNumber(value.approximate_snap_m)
      && Array.isArray(value.options) && value.options.every(entranceOption)
      && (value.preferred == null || entranceOption(value.preferred)), { signal })

export const fetchGeography = (area: string, signal: AbortSignal) =>
  request<GeographicLayers>('/areas/' + encodeURIComponent(area) + '/layers',
    (value) => record(value) && record(value.rasters), { signal })

export const fetchSegments = (area: string, layer: SegmentLayer, signal: AbortSignal) =>
  request<Segments>('/areas/' + encodeURIComponent(area) + '/segments/' + layer, collection, { signal })

export const fetchRoutes = (body: Schemas['CompareRequest'], signal: AbortSignal) =>
  request<Comparison>('/routes/compare', comparison, {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'An unexpected error interrupted the request.'
}

export const publicExamples: Record<string, Record<EndpointKey, TripEndpoint>> = {
  vesu: {
    origin: {
      label: 'Reliance Market', position: [72.77378829004374, 21.14957023329841],
      place: { id: 'be0537c5b42040fede44', position: [72.77378829004374, 21.14957023329841] },
      method: 'approximate',
    },
    destination: { label: 'Ankur Hospital', position: [72.778987, 21.1505125] },
  },
  vidyavihar: {
    origin: { label: 'Mapped junction A', position: [72.896779, 19.074129] },
    destination: { label: 'Mapped junction B', position: [72.9007554, 19.0808566] },
  },
}
