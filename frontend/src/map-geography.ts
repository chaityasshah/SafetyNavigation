import { Popup, type GeoJSONSource, type LayerSpecification, type Map as LibreMap, type MapMouseEvent } from 'maplibre-gl'
import type { FeatureCollection } from 'geojson'
import type { EndpointKey, Place } from './api'
import { imageryColors } from './MapLayersControl'
import { placeCategory, placeName, placeSources } from './place-search'

export const emptyFeatures: FeatureCollection = { type: 'FeatureCollection', features: [] }

export const contextStyles: LayerSpecification[] = [
  { id: 'segment_context', type: 'line', source: 'segment_context', paint: {
    'line-color': '#b398ff', 'line-width': 4, 'line-opacity': 0.77,
  } },
  { id: 'imagery', type: 'line', source: 'imagery', paint: {
    'line-color': ['match', ['get', 'coverage'], 'recent', imageryColors.recent, 'historical',
      imageryColors.historical, imageryColors.unavailable],
    'line-width': ['match', ['get', 'coverage'], 'unavailable', 1.5, 4],
    'line-opacity': ['match', ['get', 'coverage'], 'unavailable', 0.48, 0.92],
  } },
]

export const clusterStyle: LayerSpecification[] = [
  { id: 'place-clusters', type: 'circle', source: 'places', minzoom: 13, maxzoom: 15, filter: ['all', ['has', 'point_count'], ['>=', ['get', 'point_count'], 4]], paint: {
    'circle-radius': ['step', ['get', 'point_count'], 11, 8, 13, 25, 16, 70, 19],
    'circle-color': '#245468', 'circle-stroke-color': '#a5e6f5', 'circle-stroke-width': 1.4,
  } },

]

function paragraph(panel: HTMLElement, content: string) {
  const p = document.createElement('p')
  p.textContent = content
  panel.append(p)
}

function popupBody(title: string) {
  const panel = document.createElement('section')
  panel.className = 'geo-popup'
  const heading = document.createElement('h2')
  heading.textContent = title
  panel.append(heading)
  return panel
}

function placePopup(place: Place, onPlace: (kind: EndpointKey, place: Place) => void, close: () => void) {
  const panel = popupBody(placeName(place))
  const props = place.properties
  paragraph(panel, placeCategory(props.category) + ' Ã‚Â· ' + placeSources(props.sources))
  if (props.address) paragraph(panel, props.address)
  if (props.use_review_url) {
    if (props.use_review_url.startsWith('https://')) {
      const source = document.createElement('a')
      source.href = props.use_review_url
      source.target = '_blank'
      source.rel = 'noreferrer'
      source.textContent = 'Reviewed residential classification'
      panel.append(source)
    }
  }
  if (props.providers.length) paragraph(panel, 'Source lineage Ã‚Â· ' + props.providers.join(', '))
  paragraph(panel, 'Data licences Ã‚Â· ' + props.licenses.join(', '))
  const hours = props.hours_state === 'mapped_schedule' ? 'A mapped schedule exists. Current hours are unverified.'
    : props.hours_state.includes('conflict') ? 'Mapped hours conflict. Current hours are unverified.'
      : 'Current opening hours are unknown.'
  paragraph(panel, hours)
  paragraph(panel, props.potential_assistance
    ? 'Potential assistance. Access and staffing are unverified.'
    : 'Mapped location. Access and staffing are unverified.')
  const actions = document.createElement('div')
  actions.className = 'popup-actions'
  for (const [key, label] of [['origin', 'Use as start'], ['destination', 'Use as destination']] as const) {
    const button = document.createElement('button')
    button.type = 'button'
    button.textContent = label
    button.onclick = () => { close(); onPlace(key, place) }
    actions.append(button)
  }
  panel.append(actions)
  return panel
}

function segmentPopup(layer: string, properties: Record<string, unknown>) {
  if (layer === 'imagery') {
    const panel = popupBody('Mapillary imagery availability')
    const titles: Record<string, string> = { recent: 'Recent within the audit window',
      historical: 'Historical coverage only', unavailable: 'No nearby frame in the audited export' }
    paragraph(panel, titles[String(properties.coverage)] ?? 'Coverage unavailable')
    paragraph(panel, '20 m proximity proxy. Coverage does not establish visible street or nighttime conditions.')
    return panel
  }
  const panel = popupBody('Segment environmental context')
  const measure = (key: string, suffix: string, factor = 1) =>
    typeof properties[key] === 'number' ? (properties[key] * factor).toFixed(1) + suffix : 'Unavailable'
  paragraph(panel, 'VIIRS radiance Ã‚Â· ' + measure('viirs_avg_rad_length_weighted', ' nW/cmÃ‚Â²/sr'))
  paragraph(panel, 'Radiance data coverage Ã‚Â· ' + measure('viirs_avg_rad_valid_pct', '%'))
  paragraph(panel, 'Building footprint area (25 m buffer) Ã‚Â· ' + measure('building_area_fraction_25m', '%', 100))
  paragraph(panel, 'Mean built-up probability (25 m) Ã‚Â· ' + measure('dw_built_mean_25m', '%', 100))
  paragraph(panel, 'Mean tree-cover probability (25 m) Ã‚Â· ' + measure('dw_trees_mean_25m', '%', 100))
  paragraph(panel, 'Phase 3 environmental context. Conditions on the street remain unverified.')
  return panel
}

export function geographyClick(map: LibreMap, event: MapMouseEvent, places: Place[],
  onPlace: (kind: EndpointKey, place: Place) => void, routeSelected: (ids: string[]) => void) {
  const hits = (layer: string) => map.queryRenderedFeatures(event.point, { layers: [layer] })
  const exactRoutes = hits('route-stroke')
  if (exactRoutes.length) {
    routeSelected(exactRoutes.map((route) => String(route.properties.id)))
    return
  }
  const cluster = hits('place-clusters')[0]
  if (cluster?.geometry.type === 'Point') {
    const [lon, lat] = cluster.geometry.coordinates
    const source = map.getSource<GeoJSONSource>('places')
    source?.getClusterExpansionZoom(cluster.properties.cluster_id).then((zoom) =>
      map.easeTo({ center: [lon, lat], zoom: Math.max(15, zoom), duration: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 320 })).catch(() => {})
    return
  }
  const point = hits('locality-labels')[0] ?? hits('landmark-labels')[0] ?? hits('property-labels')[0] ?? hits('place-points')[0]
  if (point) {
    const place = places.find(({ properties }) => properties.entity_id === point.properties.entity_id)
    if (!place) return
    const popup = new Popup({ className: 'geo-popup-wrap', maxWidth: '258px' })
    return popup.setLngLat(place.geometry.coordinates)
      .setDOMContent(placePopup(place, onPlace, () => popup.remove())).addTo(map)
  }
  const routes = hits('route-hit')
  if (routes.length) {
    routeSelected(routes.map((route) => String(route.properties.id)))
    return
  }
  const segment = hits('imagery')[0] ?? hits('segment_context')[0]
  if (segment) return new Popup({ className: 'geo-popup-wrap', maxWidth: '258px' })
    .setLngLat(event.lngLat).setDOMContent(segmentPopup(segment.layer.id, segment.properties)).addTo(map)
}
