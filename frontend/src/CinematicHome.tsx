import '@fontsource/instrument-serif/latin-400.css'
import '@fontsource/instrument-serif/latin-400-italic.css'
import '@fontsource-variable/bricolage-grotesque'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { CITY_URL } from './cinematic-data'
import type { City, FilmRoute } from './cinematic-data'
import { atlasGeometry, AtlasLayers, PreviewMap, ResultBackdrop, StaticAtlas } from './cinematic-g3-map'
import { mountFilm } from './cinematic-g3-motion'
import './cinematic-g3.css'

type Atlas = ReturnType<typeof atlasGeometry>
const artwork = {
  city: 'city.webp',
  street: 'street.webp',
  foreL: 'foreground-left.webp',
  foreR: 'foreground-right.webp',
} as const
type Plate = keyof typeof artwork
const assetDirectory = '/cinematic/assets/'
const plates = [['city', 'p1'], ['street', 'p2'], ['foreL', 'p3'], ['foreR', 'p4']] as const
const statistics = [
  [5483, 'searchable locations'],
  [126, 'independent evaluation journeys'],
  [378, 'evaluated route comparisons'],
  [100, 'shortest-distance preservation in evaluation'],
] as const
const layers = [
  ['Building footprints', '#c8744f'], ['Roads and main roads', '#3b404b'],
  ['Environmental context: land cover', '#5c8c55'], ['Mapped establishments', '#ffb627'],
  ['Routing graph', '#FF2D95'],
] as const
const formatKm = (route: FilmRoute) => (route.length / 1000).toFixed(2) + ' km'
const formatShare = (value: number) => value.toFixed(1) + '%'
const positive = (value: number) => (value >= 0 ? '+' : '') + value.toFixed(1) + ' pp'

function useMedia(query: string) {
  const [matches, setMatches] = useState(() => matchMedia(query).matches)
  useEffect(() => {
    const media = matchMedia(query)
    const change = () => setMatches(media.matches)
    media.addEventListener('change', change)
    return () => media.removeEventListener('change', change)
  }, [query])
  return matches
}

function Art({ slot, id }: { slot: Plate; id?: string }) {
  return <div className="plate" id={id}>
    <img src={assetDirectory + artwork[slot]} width={1920} height={1080} alt="" decoding="async"
      fetchPriority={slot === 'city' ? 'high' : 'low'}
      onError={event => { event.currentTarget.style.visibility = 'hidden' }} />
  </div>
}

function MapLink({ href, launch = false, id }: { href: string; launch?: boolean; id?: string }) {
  return <a className="btn" id={id} href={href}>{launch ? 'Launch Map' : 'Explore Map'} <i aria-hidden="true" /></a>
}

function LayerKey() {
  return <ul className="key">{layers.map(([name, colour]) =>
    <li key={name}>{name}<i style={{ background: colour }} aria-hidden="true" /></li>)}</ul>
}

function RouteComparison({ city }: { city: City }) {
  const [short, alt] = city.routes
  const extra = Math.round(alt.length - short.length)
  const detour = (alt.length / short.length - 1) * 100
  return <dl className="trade-offs">
    <div><dt>Additional walk</dt><dd>+{extra} m <small>({detour.toFixed(1)}% detour)</small></dd></div>
    <div><dt>Main-road share</dt><dd>{positive(alt.mainRoad - short.mainRoad)}</dd></div>
    <div><dt>Near mapped establishments</dt><dd>{positive(alt.venueShare - short.venueShare)}</dd></div>
  </dl>
}

function Objectives({ city }: { city: City }) {
  const [short, alternate] = city.routes
  const rows = [
    ['Minimise walking distance', formatKm(short), formatKm(alternate)],
    ['Maximise mapped main-road share', formatShare(short.mainRoad), formatShare(alternate.mainRoad)],
    ['Maximise mapped establishment proximity', formatShare(short.venueShare), formatShare(alternate.venueShare)],
  ]
  return <div className="objective-comparison" aria-label="Three separate Pareto comparison objectives">
    <div className="objective-head"><span>F037</span><span>Shortest</span><span>Mapped alternative</span></div>
    {rows.map(([label, first, second]) => <div className="objective-row pd" key={label}>
      <span>{label}</span><strong>{first}</strong><strong>{second}</strong>
    </div>)}
    <p className="pl">An alternative must improve a mapped share, stay within the detour cap and pass the overlap screen.</p>
  </div>
}

function Statistics({ animated = false }: { animated?: boolean }) {
  return <div id={animated ? 'sg' : undefined} className="stats-grid">
    {statistics.map(([number, label]) => <div key={label} className="stat">
      <b data-n={animated ? number : undefined} className={animated && number === 100 ? 'percent' : undefined}>{animated ? '0' : number.toLocaleString('en-US')}{!animated && number === 100 ? '%' : ''}</b>
      <span>{label}</span>
    </div>)}
  </div>
}

function Credits() {
  return <details className="credits">
    <summary>© OpenStreetMap · credits</summary>
    <div className="credits-body">
      <a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>
      <a href="https://docs.overturemaps.org/attribution/">Overture Maps</a>
      <a href="https://sites.research.google/open-buildings/">Google Open Buildings · CC BY 4.0</a>
      <a href="https://dynamicworld.app/">Dynamic World · CC BY 4.0</a>
      <a href="https://docs.foursquare.com/data-products/docs/fsq-places-open-source">Foursquare Open Source Places</a>
      <a href="https://www.alltheplaces.xyz/">AllThePlaces</a>
      <span>Original SafetyNavigation illustrations.</span>
      <a href="/data/">Data download and licences</a>
    </div>
  </details>
}

function ProductPreview({ city, atlas }: { city: City; atlas: Atlas }) {
  return <div id="phone" aria-label="Read-only SafetyNavigation evaluation preview">
    <div className="scr">
      <div className="preview-brand">SafetyNavigation <small>Vesu, Surat</small></div>
      <div id="pm"><PreviewMap city={city} atlas={atlas} /></div>
      <div className="ui">
        <strong>Plan your walk <small>F037</small></strong>
        <div className="fld">From: Selected on map</div>
        <div className="fld">To: Selected on map</div>
        <span className="preview-label">Available walking routes</span>
        {city.routes.map((route, i) => <div className={'rc ' + (i ? 'p' : 'b')} key={route.id}>
          <b>{i ? 'Contextual Alternative' : 'Fastest Route'} <span>{formatKm(route)}</span></b>
          <span>{formatShare(route.mainRoad)} main roads · {formatShare(route.venueShare)} near mapped places</span>
        </div>)}
        <div className="preview-notice">Lighting unknown</div>
        <small className="dis">Evaluation preview. Locations and opening hours may be incomplete.</small>
      </div>
    </div>
  </div>
}

function StillStory({ city, atlas, href, failed, onResume }: { city: City | null; atlas: Atlas | null; href: string; failed: boolean; onResume?: () => void }) {
  return <main className="cinematic-g3 still" data-motion="reduce">
    <section className="still-opening">
      <Art slot="city" /><div className="still-copy"><h1>SafetyNavigation</h1>
        <p>A smarter way to navigate after dark.</p><MapLink href={href} />
        <small>Illustrative nighttime environment. Lighting is unverified.</small>
        {onResume && <button className="resume-motion" type="button" onClick={onResume}>Return to cinematic view</button>}
      </div>
    </section>
    <section className="still-street"><Art slot="street" /><div className="still-copy">
      <h2>The city changes when the light does.</h2><p>The shortest route is not the only route.</p>
    </div></section>
    {failed && <section className="still-section"><h2>Map preview unavailable</h2>
      <p>The evaluation preview could not load. Open the live map to plan a walk.</p><MapLink href={href} /></section>}
    {city && atlas && <>
      <section className="still-section paper"><h2>Same streets. Different surroundings.</h2>
        <StaticAtlas city={city} atlas={atlas} /><RouteComparison city={city} />
        <p>Mapped establishments may be closed or inaccessible.</p></section>
      <section className="still-section paper"><h2>Many sources. One graph.</h2>
        <StaticAtlas city={city} atlas={atlas} /><LayerKey />
        <p>Environmental context does not verify street lighting.</p></section>
      <section className="still-section"><h2>Compare, don’t guess.</h2><Objectives city={city} /></section>
    </>}
    <section className="still-section still-results"><h2>Evaluated on real results.</h2>
      <Statistics /><p>These figures describe the routing evaluation.</p></section>
    <section className="still-section still-final"><h2>See the route. Make your choice.</h2>
      {city && atlas && <ProductPreview city={city} atlas={atlas} />}
      <MapLink href={href} launch /><Credits /></section>
  </main>
}

export function CinematicHome() {
  const root = useRef<HTMLElement>(null)
  const focusAfterModeChange = useRef(false)
  const [city, setCity] = useState<City | null>(null)
  const [failed, setFailed] = useState(false)
  const [animationFailed, setAnimationFailed] = useState(false)
  const [still, setStill] = useState(false)
  const reduced = useMedia('(prefers-reduced-motion: reduce)')
  const portrait = useMedia('(max-width: 760px)')
  const staticView = reduced || still || failed || animationFailed
  const href = '/map' + window.location.search + window.location.hash
  const atlas = useMemo(() => city ? atlasGeometry(city) : null, [city])

  useEffect(() => {
    const controller = new AbortController()
    fetch(CITY_URL, { signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error('Evaluation preview unavailable')
      return response.json() as Promise<City>
    }).then(data => {
      if (!controller.signal.aborted) setCity(data)
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true)
    })
    return () => controller.abort()
  }, [])

  useLayoutEffect(() => {
    if (!atlas || staticView || !root.current) return
    try {
      return mountFilm(root.current)
    } catch {
      setAnimationFailed(true)
    }
  }, [atlas, staticView, portrait])

  useLayoutEffect(() => {
    if (!focusAfterModeChange.current) return
    focusAfterModeChange.current = false
    document.querySelector<HTMLElement>(staticView ? '.resume-motion' : '#hero a')?.focus({ preventScroll: true })
  }, [staticView])

  function changeStill(value: boolean) {
    focusAfterModeChange.current = true
    window.scrollTo(0, 0)
    setStill(value)
  }

  if (staticView) return <StillStory city={city} atlas={atlas} href={href} failed={failed}
    onResume={still && !reduced && !failed && !animationFailed ? () => changeStill(false) : undefined} />

  return <main className="cinematic-g3" ref={root} data-motion="scroll">
    <div id="stage">
      <div className="L" id="plates" aria-hidden="true">
        {plates.map(([slot, id]) => <Art key={slot} slot={slot} id={id} />)}
      </div>
      <div className="L" id="look" aria-hidden="true" /><div className="L" id="ts" aria-hidden="true" />
      <div className="L" id="paper" aria-hidden="true" /><div className="L" id="ink" aria-hidden="true" />
      <div className="L" id="blue" aria-hidden="true">{atlas && <ResultBackdrop atlas={atlas} />}</div>
      <div className="L" id="cta" aria-hidden="true" />
      <div className="L" id="mapwrap">{city && atlas && <AtlasLayers city={city} atlas={atlas} />}</div>
      <div className="L" id="pareto">{city && <Objectives city={city} />}</div>
      <div className="L" id="stats"><Statistics animated /></div>
      {city && atlas && <ProductPreview city={city} atlas={atlas} />}
      <section id="hero">
        <h1>SafetyNavigation</h1><p>A smarter way to navigate after dark.</p><MapLink href={href} />
      </section>
      <section className="t" id="t1"><h2>The city changes when the light does.</h2>
        <p>Streets you know by day become choices after dark.</p></section>
      <section className="t dk" id="t2"><h2>The shortest route isn’t the only route.</h2>
        <p>Blue: the shortest walk on the mapped network.</p></section>
      <section className="t dk r" id="t3"><h2>Same streets. Different surroundings.</h2>
        {city && <RouteComparison city={city} />}
        <p>Rose: the mapped contextual alternative.</p></section>
      <section className="t r top" id="t4"><h2>Many sources. One graph.</h2>
        <p>Separate layers, one walking graph, searched with graph algorithms.</p><LayerKey /></section>
      <section className="t" id="t5"><h2>Compare, don’t guess.</h2>
        <p>Pareto comparison balances three separate mapped objectives.</p></section>
      <section className="t top" id="t6"><h2>Evaluated on real results.</h2>
        <p>These figures describe how the routing was tested.</p></section>
      <section className="t" id="t7"><h2>See the route. Make your choice.</h2>
        <p>Compare mapped surroundings in the live navigation app.</p><MapLink href={href} launch /></section>
    </div>
    <div id="hud">
      <div className="lg" aria-hidden="true">SafetyNavigation</div>
      <MapLink id="hb" href={href} />
      <p id="cap">Illustrative nighttime environment. Lighting is unverified.</p>
      <div id="pb" aria-hidden="true"><i /></div>
      <div className="film-utilities"><Credits /><button type="button" onClick={() => changeStill(true)}>Still view</button></div>
    </div>
  </main>
}
