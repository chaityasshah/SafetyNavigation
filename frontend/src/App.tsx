import './styles.css'
import { ChevronDown, Navigation, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { EXPANDED_AREA, errorMessage, fetchAreas, fetchContext, fetchGeography, fetchMap, fetchPlaces, fetchRoutes, publicExamples } from './api'
import type { Area, Comparison, Context, EndpointKey, EntranceOption, GeographicLayers, MapData, Place, PlaceInventory, Position, Scenario, TripEndpoint } from './api'
import { TripPanel, EvidencePanel } from './TripPanel'
import { hasAdjustment, resolveEndpoint, usePlaceAccess } from './endpoint-access'
import { placeName } from './place-search'
const WalkMap = lazy(() => import('./WalkMap').then(({ WalkMap }) => ({ default: WalkMap })))

type Endpoints = Record<EndpointKey, TripEndpoint | null>
const empty: Endpoints = { origin: null, destination: null }

const areaNames: Record<string, string> = {
  [EXPANDED_AREA]: 'Vesu, Surat · 5 km',
  vesu: 'Vesu, Surat · original 700 m pilot',
  vidyavihar: 'Vidyavihar, Mumbai',
}
const requestedArea = new URLSearchParams(window.location.search).get('area')
const initialArea = requestedArea && Object.hasOwn(areaNames, requestedArea) ? requestedArea : EXPANDED_AREA
const initialEndpoints = publicExamples[initialArea] ?? empty

export function App() {
  const [areas, setAreas] = useState<Area[]>([])
  const [areaId, setAreaId] = useState(initialArea)
  const [context, setContext] = useState<Context | null>(null)
  const [data, setData] = useState<MapData | null>(null)
  const [endpoints, setEndpoints] = useState<Endpoints>(initialEndpoints)
  const [queries, setQueries] = useState({ origin: initialEndpoints.origin?.label ?? '', destination: initialEndpoints.destination?.label ?? '' })
  const [places, setPlaces] = useState<PlaceInventory | null>(null)
  const [layers, setLayers] = useState<GeographicLayers | null>(null)
  const [placesLoading, setPlacesLoading] = useState(true)
  const [preview, setPreview] = useState<Place | null>(null)
  const [focusPoint, setFocusPoint] = useState<Position | null>(null)
  const [picking, setPicking] = useState<EndpointKey | null>(null)
  const [scenario, setScenario] = useState<Scenario>('evening')
  const [detour, setDetour] = useState(30)
  const [loading, setLoading] = useState(false)
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const [originalComparison, setOriginalComparison] = useState<Comparison | null>(null)
  const [comparingOriginal, setComparingOriginal] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [serviceError, setServiceError] = useState<string | null>(null)
  const [comparisonError, setComparisonError] = useState<string | null>(null)
  const [retry, setRetry] = useState(0)
  const [topic, setTopic] = useState<'How it works' | 'About' | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const activeRequest = useRef<AbortController | null>(null)
  const originAccess = usePlaceAccess(areaId, endpoints.origin?.place?.id)
  const destinationAccess = usePlaceAccess(areaId, endpoints.destination?.place?.id)
  const resolved = useMemo(() => ({
    origin: resolveEndpoint(endpoints.origin, originAccess.access),
    destination: resolveEndpoint(endpoints.destination, destinationAccess.access),
  }), [endpoints, originAccess.access, destinationAccess.access])
  const accessBlocked = Boolean(
    (resolved.origin?.method === 'approximate' && originAccess.access?.fallback_issue)
    || (resolved.destination?.method === 'approximate' && destinationAccess.access?.fallback_issue))
  const accessPending = originAccess.pending || destinationAccess.pending
  const area = areas.find((item) => item.area_id === areaId) ?? null
  const areaName = areaNames[areaId] ?? area?.name ?? areaId
  const areaUnavailable = areas.length > 0 && !area?.available
  const areaError = areaUnavailable ? areaName + ' is unavailable. Select another available pilot or retry the backend.' : serviceError

  useEffect(() => {
    const controller = new AbortController()
    fetchAreas(controller.signal)
      .then((items) => {
        if (controller.signal.aborted) return
        setAreas(items)
        if (!items.length) setServiceError('No pilot snapshots are loaded in the backend.')
      })
      .catch((error: unknown) => { if (!controller.signal.aborted) setServiceError(errorMessage(error)) })
    return () => controller.abort()
  }, [retry])

  useEffect(() => {
    const controller = new AbortController()
    fetchContext(areaId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setContext(value) })
      .catch((error: unknown) => { if (!controller.signal.aborted) setServiceError(errorMessage(error)) })
    if (areaId !== EXPANDED_AREA) fetchMap(areaId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setData(value) })
      .catch(() => { if (!controller.signal.aborted) setData(null) })
    if (areaId !== EXPANDED_AREA) fetchPlaces(areaId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setPlaces(value) })
      .catch(() => { if (!controller.signal.aborted) setPlaces(null) })
      .finally(() => { if (!controller.signal.aborted) setPlacesLoading(false) })
    else setPlacesLoading(false)
    fetchGeography(areaId, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setLayers(value) })
      .catch(() => { if (!controller.signal.aborted) setLayers(null) })
    return () => controller.abort()
  }, [areaId, retry])

  useEffect(() => () => activeRequest.current?.abort(), [])
  useEffect(() => {
    const onEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') setPicking(null) }
    window.addEventListener('keydown', onEscape)
    return () => window.removeEventListener('keydown', onEscape)
  }, [])

  function invalidate() {
    activeRequest.current?.abort()
    activeRequest.current = null
    setLoading(false)
    setComparingOriginal(false)
    setOriginalComparison(null)
    setComparison(null)
    setSelected(null)
    setComparisonError(null)
  }

  function changeArea(id: string) {
    invalidate()
    setAreaId(id)
    const url = new URL(window.location.href)
    url.searchParams.set('area', id)
    window.history.replaceState(null, '', url)
    setContext(null)
    setData(null)
    const example = publicExamples[id] ?? empty
    setEndpoints(example)
    setQueries({ origin: example.origin?.label ?? '', destination: example.destination?.label ?? '' })
    setPlaces(null)
    setLayers(null)
    setPlacesLoading(true)
    setFocusPoint(null)
    setPreview(null)
    setPicking(null)
    setServiceError(null)
  }

  function updateEndpoint(key: EndpointKey, value: TripEndpoint | null, query = value?.label ?? '') {
    invalidate()
    setPreview(null)
    setEndpoints((previous) => ({ ...previous, [key]: value }))
    setQueries((previous) => ({ ...previous, [key]: query }))
  }

  function choosePlace(key: EndpointKey, place: Place) {
    updateEndpoint(key, {
      position: place.geometry.coordinates, label: placeName(place), method: 'approximate',
      place: { id: place.properties.entity_id, position: place.geometry.coordinates },
    })
    setFocusPoint([...place.geometry.coordinates])
    setPicking(null)
  }

  function pickPoint(position: Position) {
    if (!picking) return
    const current = resolved[picking]
    updateEndpoint(picking, current?.place
      ? { ...current, position, method: 'manual' } : { position, label: 'Selected on map' })
    setPicking(picking === 'origin' && !endpoints.destination ? 'destination' : null)
  }

  function chooseEntrance(key: EndpointKey, option: EntranceOption) {
    const current = resolved[key]
    if (!current) return
    updateEndpoint(key, { ...current, position: option.position, method: option.source })
    setPicking(null)
    setFocusPoint([...option.position])
  }

  function restorePlacePoint(key: EndpointKey) {
    const endpoint = resolved[key]
    if (!endpoint?.place) return
    updateEndpoint(key, { ...endpoint, method: 'approximate', position: endpoint.place.position, useOriginal: true })
    setFocusPoint([...endpoint.place.position])
  }

  async function findRoutes(useOriginal = false) {
    const { origin, destination } = resolved
    if (!origin || !destination || !context || !area?.available || activeRequest.current || accessPending || (!useOriginal && accessBlocked)) return
    if (useOriginal && !comparison) return
    const controller = new AbortController()
    activeRequest.current = controller
    if (useOriginal) setComparingOriginal(true)
    else {
      setLoading(true)
      setComparison(null)
      setOriginalComparison(null)
      setSelected(null)
    }
    setPicking(null)
    setComparisonError(null)
    try {
      const result = await fetchRoutes({
        area_id: areaId,
        origin: useOriginal ? origin.place?.position ?? origin.position : origin.position,
        destination: useOriginal ? destination.place?.position ?? destination.position : destination.position,
        departure: useOriginal ? comparison?.departure : undefined,
        scenario, max_detour_pct: detour, preference: 'distance', automatic_options: true,
      }, controller.signal)
      if (activeRequest.current !== controller || controller.signal.aborted) return
      if (useOriginal) setOriginalComparison(result)
      else {
        setComparison(result)
        setSelected(result.routes[0]?.route_id ?? null)
      }
    } catch (error) {
      if (activeRequest.current === controller && !controller.signal.aborted) setComparisonError(errorMessage(error))
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null
        setLoading(false)
        setComparingOriginal(false)
      }
    }
  }

  const select = useCallback((id: string) => setSelected(id), [])
  const selectedRoute = comparison?.routes.find((route) => route.route_id === selected && route.distance_m > 0)

  function openInfo(value: 'How it works' | 'About') {
    setTopic(value)
    dialog.current?.showModal()
  }

  return <>
    <header className="masthead">
      <button type="button" className="mobile-menu" aria-label="About SafetyNavigation" onClick={() => openInfo('About')}><Navigation size={21} /></button>
      <div className="brand"><Navigation size={27} aria-hidden="true" /><span>SafetyNavigation</span></div>
      <nav aria-label="Main navigation">
        <a className="current" href="#trip" aria-current="page">Explore</a>
        <button type="button" onClick={() => openInfo('How it works')}>How it works</button>
        <button type="button" onClick={() => openInfo('About')}>About</button>
      </nav>
      <label className="area-control">
        <span className="area-dot" aria-hidden="true" />
        <select aria-label="Pilot area" value={areaId} onChange={(event) => changeArea(event.target.value)}>
          {areas.map(({ area_id, available, name }) => <option key={area_id} value={area_id}>
            {(areaNames[area_id] ?? name) + (!available ? ' · unavailable' : '')}
          </option>)}
          {!area && <option value={areaId}>{areaName + (areaUnavailable ? ' · unavailable' : '')}</option>}
        </select>
        <span className="mobile-area-name" aria-hidden="true">{areaId === EXPANDED_AREA ? 'Vesu · 5 km' : areaId === 'vesu' ? 'Vesu' : 'Vidyavihar'}</span>
        <ChevronDown size={14} aria-hidden="true" />
      </label>
    </header>
    <main id="trip" className="workspace">
      <Suspense fallback={<div className="walk-map map-loading" role="status">Loading map…</div>}>
      <WalkMap areaId={areaId} area={area} context={context} data={data} endpoints={resolved} picking={picking}
        places={places} layers={layers} focusPoint={focusPoint} preview={preview} onPlace={choosePlace}
        onPoint={pickPoint} comparison={comparison} originalComparison={originalComparison}
        access={{ origin: originAccess.access, destination: destinationAccess.access }} selected={selected} onSelect={select} />
      </Suspense>
      <TripPanel key={areaId} endpoints={resolved} queries={queries} places={places} placesLoading={placesLoading}
        areaId={areaId} areaName={areaName}
        onEdit={(key, text) => { setPicking(null); updateEndpoint(key, null, text) }} onPlace={choosePlace}
        access={{ origin: originAccess.access, destination: destinationAccess.access }}
        checking={{ origin: originAccess.pending, destination: destinationAccess.pending }}
        onPreview={(place) => { setPreview(place); setFocusPoint([...place.geometry.coordinates]) }}
        onEntrance={chooseEntrance} onRestore={restorePlacePoint}
        comparingOriginal={comparingOriginal} originalComparison={originalComparison}
        canCompare={Boolean(!originAccess.access?.fallback_issue && !destinationAccess.access?.fallback_issue
          && (hasAdjustment(resolved.origin) || hasAdjustment(resolved.destination)))}
        onCompare={() => findRoutes(true)}
        picking={picking} onPick={(key) => {
          setPicking(picking === key ? null : key)
          const endpoint = resolved[key]
          if (picking !== key && endpoint?.place) setFocusPoint([...endpoint.position])
        }}
        onClear={(key) => { updateEndpoint(key, null); setPicking(null) }}
        onSwap={() => {
          invalidate()
          setPicking(null)
          setEndpoints({ origin: endpoints.destination, destination: endpoints.origin })
          setQueries({ origin: queries.destination, destination: queries.origin })
        }}
        scenario={scenario} detour={detour}
        onScenario={(value) => { if (value !== scenario) { invalidate(); setScenario(value) } }}
        onDetour={(value) => { invalidate(); setDetour(value) }}
        loading={loading} ready={Boolean(area?.available && context && !accessPending && !accessBlocked)} onSearch={() => findRoutes()}
        error={comparisonError} comparison={comparison} selected={selected} onSelect={select} />
      {selectedRoute && comparison && <EvidencePanel route={selectedRoute} comparison={comparison} />}
      {areaError && <aside className="service-error" role="alert">{areaError}
        <button type="button" onClick={() => { setServiceError(null); setPlacesLoading(true); setRetry(retry + 1) }}>Retry</button>
      </aside>}
      <p className="privacy-note">Research prototype · Route requests are transient</p>
    </main>
    <dialog ref={dialog} className="info-dialog" onClose={() => setTopic(null)}>
      <button className="dialog-close" aria-label="Close" onClick={() => dialog.current?.close()}><X size={20} /></button>
      <h2>{topic}</h2>
      {topic === 'How it works' ? <p>Compare mapped walking routes by distance, mapped main-road share, turns and qualifying illumination evidence. Select a card to see its route and evidence.</p>
        : <p>SafetyNavigation is a walking research prototype for Vesu and Vidyavihar. Available evidence is incomplete and cannot guarantee personal safety.</p>}
    </dialog>
  </>
}
