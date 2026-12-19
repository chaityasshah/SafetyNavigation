import type { City, Point } from './cinematic-data'
import { BLUE, ROSE } from './cinematic-data'

const line = (points: Point[]) => 'M' + points.map(point => point.join(' ')).join('L')
const polygons = (city: City) => city.buildings.map(polygon =>
  polygon.map(ring => line(ring) + 'Z').join('')).join('')

const palette: Record<string, string> = {
  '0': '#7ba8bd', '1': '#72946b', '2': '#96a875', '3': '#8ca699',
  '4': '#b9b17b', '5': '#a2ab70', '6': '#d9c4a7', '7': '#c6aa87', '8': '#eee5d4',
}

function environmentPaths(city: City) {
  const { bounds, width, values } = city.environment
  const [left, top, right, bottom] = bounds
  const rows = values.length / width
  const dx = (right - left) / width
  const dy = (bottom - top) / rows
  const paths: Record<string, string> = {}
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < width;) {
      const value = values[y * width + x]
      const first = x++
      while (x < width && values[y * width + x] === value) x++
      if (!(value in palette)) continue
      const w = (x - first) * dx
      paths[value] = (paths[value] ?? '') + 'M' + (left + first * dx).toFixed(2) + ' ' +
        (top + y * dy).toFixed(2) + 'h' + w.toFixed(2) + 'v' + dy.toFixed(2) +
        'h-' + w.toFixed(2) + 'Z'
    }
  }
  return paths
}

export function atlasGeometry(city: City) {
  const [left, top, right, bottom] = city.bounds
  const roads = [0, 1, 2].map(tier => city.roads.filter(road => road[0] === tier)
    .map(road => line(road[1])).join(''))
  return {
    viewBox: [left, top, right - left, bottom - top].join(' '),
    roads,
    buildings: polygons(city),
    landCover: environmentPaths(city),
    routes: city.routes.map(route => line(route.coordinates)),
    arterial: city.routes.map(route => route.arterial.map(line).join('')),
  }
}

type Atlas = ReturnType<typeof atlasGeometry>

function StreetLines({ atlas, dark = false }: { atlas: Atlas; dark?: boolean }) {
  return <g className="ln">
    {atlas.roads.map((d, tier) => <path key={'c' + tier} d={d} stroke={dark ? '#1b2b36' : '#f9eed5'}
      strokeWidth={[6, 11, 19][tier]} />)}
    {atlas.roads.map((d, tier) => <path key={tier} d={d}
      stroke={dark ? ['#304553', '#49606e', '#7c92a0'][tier] : ['#9b927e', '#68655d', '#3b404b'][tier]}
      strokeWidth={[2, 5, 12][tier]} />)}
    {!dark && <path d={atlas.roads[2]} stroke="#f3d98b" strokeWidth="1.8" strokeDasharray="8 8" />}
  </g>
}

function Endpoints({ city, dark = false }: { city: City; dark?: boolean }) {
  const points = city.routes[0].coordinates
  return <g>
    {[points[0], points.at(-1)!].map(([x, y], i) =>
      <g key={i} data-pin={i === 0 ? 'start' : 'end'}>
        <circle cx={x} cy={y} r="15" stroke={dark ? '#f9f6ed' : '#fff'} strokeWidth="3"
          fill={i === 0 ? BLUE : ROSE} />
        <circle cx={x} cy={y} r="5" fill="#fff" />
      </g>)}
  </g>
}

function RouteLines({ atlas, preview = false }: { atlas: Atlas; preview?: boolean }) {
  return <g className="ln">
    {atlas.routes.map((d, i) => <g key={i}>
      <path className={preview ? 'pr route-casing' : 'rt route-casing'} data-route={i}
        d={d} pathLength={1} stroke={preview ? '#101820' : '#fff4db'} strokeWidth={i ? 15 : 17} />
      <path className={preview ? 'pr route-line' : 'rt route-line'} data-route={i}
        id={preview ? undefined : i ? 'rp' : 'rb'} d={d} pathLength={1}
        stroke={i ? ROSE : BLUE} strokeWidth={i ? 10 : 12} />
    </g>)}
  </g>
}

export function AtlasLayers({ city, atlas }: { city: City; atlas: Atlas }) {
  const [x, y, right, bottom] = city.bounds
  const rect = { x, y, width: right - x, height: bottom - y }
  return <div id="mi" style={{ aspectRatio: (right - x) / (bottom - y) }} aria-hidden="true">
    <svg className="atlas-environment" viewBox={atlas.viewBox}>
      <rect {...rect} fill="#e9dcbc" />
      {Object.entries(atlas.landCover).map(([value, d]) =>
        <path key={value} d={d} fill={palette[value]} opacity=".55" />)}
      <rect {...rect} fill="none" stroke="#b6a788" strokeWidth="3" />
    </svg>
    <div id="bw">
      <svg viewBox={atlas.viewBox}><rect {...rect} className="layer-sheet" fill="#f8e7ca" stroke="#bda282" strokeWidth="2" /><path d={atlas.buildings} fill="#7f6a57" opacity=".55"
        transform="translate(3 4)" fillRule="evenodd" /></svg>
      <svg viewBox={atlas.viewBox}><path d={atlas.buildings} fill="#b77a55" stroke="#986c4b"
        strokeWidth="1" fillRule="evenodd" /></svg>
      <svg viewBox={atlas.viewBox}><path d={atlas.buildings} fill="#e0c5a2" stroke="#ac8769"
        strokeWidth="1" fillRule="evenodd" /></svg>
    </div>
    <svg className="atlas-roads" viewBox={atlas.viewBox}><rect {...rect} className="layer-sheet" fill="#f3ead7" stroke="#b8a68b" strokeWidth="2" /><StreetLines atlas={atlas} />
      <RouteLines atlas={atlas} /><Endpoints city={city} />
    </svg>
    <svg className="atlas-places" viewBox={atlas.viewBox}>
      <rect {...rect} className="layer-sheet" fill="#f7e7ca" stroke="#b9a183" strokeWidth="2" />
      <path className="ln" d={atlas.arterial[1]} stroke="#007ba7" strokeWidth="27" opacity=".13" />
      {city.venues.map(([[vx, vy], mask], i) => <g className="poi" key={i} data-proximity-mask={mask}>
        <circle cx={vx} cy={vy} r={mask ? 18 : 9} fill="#ffb627" opacity={mask ? '.35' : '.2'} />
        <path d={'M' + vx + ' ' + vy + 'l-5 -12a6 6 0 1 1 10 0z'} fill="#ffb627"
          stroke="#614116" strokeWidth="1.4" />
      </g>)}
    </svg>
    <svg className="atlas-graph" viewBox={atlas.viewBox}>
      <rect {...rect} className="layer-sheet" fill="#f7e7df" stroke="#b98a9e" strokeWidth="2" />
      <path className="ln" d={atlas.roads.join('')} stroke={ROSE} strokeWidth="2.2" />
      {city.nodes.map(([nx, ny], i) => <circle key={i} cx={nx} cy={ny} r="4" fill="#211924" stroke="#fff" strokeWidth="1.4" />)}
    </svg>
  </div>
}

export function ResultBackdrop({ atlas }: { atlas: Atlas }) {
  return <svg viewBox={atlas.viewBox} preserveAspectRatio="xMidYMid slice" aria-hidden="true">
    <path className="ln" d={atlas.roads.join('')} stroke="#fff" strokeWidth="2.8" opacity=".55" />
    {atlas.routes.map((d, i) => <path key={i} className="ln" d={d} stroke={i ? ROSE : '#8fe0ff'}
      strokeWidth="9" opacity=".8" />)}
  </svg>
}

export function PreviewMap({ city, atlas }: { city: City; atlas: Atlas }) {
  return <svg viewBox={atlas.viewBox} preserveAspectRatio="xMidYMid meet" role="img"
    aria-label="The evaluated F037 walking routes on the mapped street network">
    <path d={atlas.buildings} fill="#202f3a" stroke="#33434e" strokeWidth="1" fillRule="evenodd" />
    <StreetLines atlas={atlas} dark />
    <RouteLines atlas={atlas} preview />
    <Endpoints city={city} dark />
  </svg>
}

export function StaticAtlas({ city, atlas }: { city: City; atlas: Atlas }) {
  return <svg viewBox={atlas.viewBox} role="img" aria-label="Actual F037 road network, buildings and evaluated walking routes">
    <path d={atlas.buildings} fill="#d5b893" stroke="#a98b69" strokeWidth="1" fillRule="evenodd" />
    <StreetLines atlas={atlas} />
    <RouteLines atlas={atlas} preview />
    <Endpoints city={city} />
    {city.venues.filter(([, mask]) => mask > 0).map(([[x, y]], i) =>
      <circle key={i} cx={x} cy={y} r="10" fill="#ffb627" stroke="#614116" strokeWidth="2" />)}
  </svg>
}
