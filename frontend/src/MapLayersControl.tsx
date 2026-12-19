import { ChevronDown, Layers3, RotateCcw } from 'lucide-react'
import { basemaps, type Basemap } from './basemap'
import type { ReactNode } from 'react'
import type { GeographicLayers, PlaceInventory, RasterId } from './api'
import { placeGroup, placeGroups, type PlaceGroup } from './place-search'

export const rasterTitles: Record<RasterId, string> = {
  viirs: 'VIIRS nighttime radiance',
  landcover: 'Dynamic World land cover',
  built: 'Built-up probability',
  trees: 'Tree-cover probability',
}
export const imageryColors = {
  recent: '#52e0ca', historical: '#f4b46a', unavailable: '#738394',
}

type Props = {
  basemap: Basemap
  onBasemap: (value: Basemap) => void
  basemapNotice: string | null
  places: PlaceInventory | null
  groups: PlaceGroup[]
  onGroup: (group: PlaceGroup) => void
  buildings: boolean
  hasBuildings: boolean
  onBuildings: (value: boolean) => void
  boundary: boolean
  onBoundary: (value: boolean) => void
  layers: GeographicLayers | null
  raster: RasterId | null
  onRaster: (id: RasterId | null) => void
  opacity: number
  onOpacity: (value: number) => void
  contextVisible: boolean
  onContext: (value: boolean) => void
  imagery: boolean
  onImagery: (value: boolean) => void
  onReset: () => void
  error: string | null
}

function Swatch({ color }: { color: string }) {
  return <span className="layer-swatch" style={{ backgroundColor: color }} aria-hidden="true" />
}

function Group({ title, count, startOpen, children }: { title: string; count: number; startOpen?: boolean; children: ReactNode }) {
  return <details className="layer-group" open={startOpen}>
    <summary><span>{title}</span><output aria-label={count + ' enabled'}>{count}</output><ChevronDown size={13} /></summary>
    <div className="layer-options">{children}</div>
  </details>
}

function Toggle({ label, on, disabled, change, color }: {
  label: string; on: boolean; disabled?: boolean; change: (value: boolean) => void; color?: string
}) {
  return <label className="layer-switch">
    {color && <Swatch color={color} />}<span>{label}</span>
    <input type="checkbox" role="switch" checked={on && !disabled} disabled={disabled}
      onChange={(event) => change(event.currentTarget.checked)} />
    <span className="switch-track" aria-hidden="true" />
  </label>
}

export function MapLayersControl(props: Props) {
  const raster = props.raster && props.layers?.rasters?.[props.raster]
  const visiblePlaces = props.places?.features.filter((point) => point.properties.map_visible !== false) ?? []
  const available = new Set(visiblePlaces.map((point) => placeGroup(point.properties.category)))
  const placesEnabled = props.groups.filter((value) => available.has(value)).length
  return <details className="map-layers">
    <summary aria-label="Map layers"><Layers3 size={17} /> <span>Map layers</span></summary>
    <div className="layer-panel">
      <div className="layer-heading"><strong>Map layers</strong>
        <button type="button" className="layer-reset" onClick={props.onReset}><RotateCcw size={13} /> Reset to defaults</button></div>
      <div className="basemap-selection">
        <label htmlFor="basemap-style">Basemap style</label>
        <select id="basemap-style" value={props.basemap}
          onChange={(event) => props.onBasemap(event.currentTarget.value as Basemap)}>
          {Object.entries(basemaps).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
        <p>Online styles send map tile requests for the visible area to OpenFreeMap. The local map works offline.</p>
        {props.basemapNotice && <p role="status">{props.basemapNotice}</p>}
      </div>
      <Group title="Places and Businesses" count={placesEnabled} startOpen>
        {Object.entries(placeGroups).map(([key, style]) => {
          const group = key as PlaceGroup
          return <Toggle key={key} label={style.label} color={style.color} disabled={!available.has(group)}
            on={props.groups.includes(group)} change={() => props.onGroup(group)} />
        })}
        <p>{props.places?.note ?? 'Local place inventory unavailable.'} Categories with no mapped points are disabled.</p>
        {!!visiblePlaces.length && <p>Select a cluster to zoom in.</p>}
        {visiblePlaces.some((point) => point.properties.sources.includes('overture')) && <p>
          <a href="https://docs.overturemaps.org/attribution/" target="_blank" rel="noreferrer">Overture Maps and source licences</a>
        </p>}
      </Group>
      <Group title="Infrastructure" count={Number(props.boundary) + Number(props.buildings && props.hasBuildings)}>
        <Toggle label="Pilot boundary" on={props.boundary} change={props.onBoundary} />
        <Toggle label="Building footprints" on={props.buildings} disabled={!props.hasBuildings} change={props.onBuildings} />
        <p>{props.hasBuildings ? 'Google Open Buildings · May 2023 · CC BY 4.0' : 'No local footprint export loaded.'}</p>
      </Group>
      <Group title="Satellite and Environment" count={Number(Boolean(raster)) + Number(props.contextVisible)}>
        {Object.entries(rasterTitles).map(([key, title]) => {
          const id = key as RasterId
          return <Toggle key={id} label={title} on={props.raster === id} disabled={!props.layers?.rasters?.[id]}
            change={(value) => props.onRaster(value ? id : null)} />
        })}
        {Object.keys(props.layers?.rasters ?? {}).length !== Object.keys(rasterTitles).length
          && <p>Disabled overlays require a valid converted local raster export.</p>}
        {raster && <div className="raster-legend">
          <label className="opacity-control">Overlay opacity <output>{Math.round(props.opacity * 100)}%</output>
            <input aria-label="Overlay opacity" type="range" min="0.15" max="1" step="0.05"
              value={props.opacity} onChange={(e) => props.onOpacity(e.currentTarget.valueAsNumber)} />
          </label>
          <strong>{raster.unit}</strong>
          <ul>{raster.legend.map(([label, color]) => <li key={label}><Swatch color={color} />{label}</li>)}</ul>
          <p>{raster.period} · {raster.resolution}</p>
          <p>{raster.note}</p>
          <p><a href={raster.url} target="_blank" rel="noreferrer">{raster.source}</a></p>
        </div>}
        <Toggle label="Segment environmental context" on={props.contextVisible}
          disabled={!props.layers?.segment_context} change={props.onContext} />
        {props.contextVisible && <p>Select a purple segment to see its Phase 3 contextual measurements.</p>}
      </Group>
      <Group title="Evidence Availability" count={Number(props.imagery)}>
        <Toggle label="Historical imagery coverage" on={props.imagery} disabled={!props.layers?.imagery} change={props.onImagery} />
        {!props.layers?.imagery && <p>No matching derived imagery coverage available for this pilot.</p>}
        {props.imagery && <>
          <ul className="imagery-legend">
            <li><Swatch color={imageryColors.recent} /> Recent at audit · since {props.layers?.imagery_cutoff}</li>
            <li><Swatch color={imageryColors.historical} /> Earlier historical coverage only</li>
            <li><Swatch color={imageryColors.unavailable} /> No coverage in export</li>
          </ul>
          <p>Mapillary proximity within 20 m, assessed {props.layers?.imagery_reference}. Coverage cannot establish lighting or pedestrian conditions.</p>
          <p><a href="https://help.mapillary.com/hc/en-us/articles/115001777705-OpenStreetMap-compatibility"
            target="_blank" rel="noreferrer">Mapillary-derived coverage · ODbL</a></p>
        </>}
      </Group>
      {props.error && <p role="status">{props.error}</p>}
    </div>
  </details>
}
