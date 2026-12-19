import { ArrowDownUp, ArrowRight, ChevronDown, Clock3, CornerDownRight, Info, LoaderCircle, MapPin, Moon, Route as RouteIcon, Sun } from 'lucide-react'
import type { CSSProperties, ReactNode } from 'react'
import type { Comparison, EndpointKey, EntranceOption, Place, PlaceAccess, PlaceInventory, Route, Scenario, TripEndpoint } from './api'

import { extraMinutes, minutes } from './duration'
import { AccessComparison, EndpointDetails } from './EndpointDetails'
import { LocationField } from './LocationField'

type Endpoints = Record<EndpointKey, TripEndpoint | null>
type Props = {
  endpoints: Endpoints
  queries: Record<EndpointKey, string>
  places: PlaceInventory | null
  placesLoading: boolean
  areaId: string
  areaName: string
  onEdit: (key: EndpointKey, text: string) => void
  onPlace: (key: EndpointKey, place: Place) => void
  onPreview: (place: Place) => void
  picking: EndpointKey | null
  onPick: (key: EndpointKey) => void
  onSwap: () => void
  onClear: (key: EndpointKey) => void
  access: Record<EndpointKey, PlaceAccess | null>
  checking: Record<EndpointKey, boolean>
  onEntrance: (key: EndpointKey, option: EntranceOption) => void
  onRestore: (key: EndpointKey) => void
  canCompare: boolean
  comparingOriginal: boolean
  originalComparison: Comparison | null
  onCompare: () => void
  scenario: Scenario
  detour: number
  onScenario: (scenario: Scenario) => void
  onDetour: (detour: number) => void
  loading: boolean
  ready: boolean
  onSearch: () => void
  error: string | null
  comparison: Comparison | null
  selected: string | null
  onSelect: (id: string) => void
}

const percentage = (ratio: number) => Math.round(100 * ratio) + '%'
const metres = (value: number) => Math.round(value) + ' m'
const units = (value: number) => value < 1000 ? metres(value) : (value / 1000).toFixed(2) + ' km'

const contextMessages = {
  unavailable: 'Mapped comparison is unavailable for this area.',
  no_distinct_candidate: 'No distinct mapped alternative was found within your detour limit.',
  outside_comparable_coverage: 'Available routes extend beyond comparable mapped coverage.',
  no_material_improvement: 'No distinct route gained at least 10 points on either mapped measure.',
  overlaps_displayed_route: 'The mapped alternative overlaps another displayed route.',
}

function mappedChange(label: string, change: number) {
  const points = 100 * change
  if (Math.abs(points) < 0.05) return label + ' unchanged'
  return label + ' ' + (points > 0 ? '+' : '\u2212') + Math.abs(points).toFixed(1) + ' points'
}

function RouteCard({ route, comparison, active, select }: { route: Route; comparison: Comparison; active: boolean; select: () => void }) {
  const roles = comparison.option_labels?.[route.route_id] ?? []
  const fastest = roles.includes('fastest')
  const contextual = roles.includes('contextual')
  const baseline = comparison.routes[0]
  const frontage = route.mapped_context?.establishment_share
  const baseFrontage = baseline.mapped_context?.establishment_share
  const gap = route.mapped_context?.longest_mapped_gap_m
  const baseGap = baseline.mapped_context?.longest_mapped_gap_m
  const title = fastest ? 'Fastest Route' : roles.includes('illumination') ? 'Better-supported illumination route'
    : contextual ? 'Mapped trade-off' : roles.includes('main_road') ? 'Main-road Alternative' : 'Fewer Turns'
  const extra = extraMinutes(route.duration_min, comparison.routes[0].duration_min)
  return <button type="button" className={'route-card' + (active ? ' active' : '')}
    aria-pressed={active} onClick={select}>
    <span className="card-top"><span className="duration">{minutes(route.duration_min)}</span>
      <span className="card-distance">{units(route.distance_m)}</span>
      {active && <span className="badge active-badge">Active</span>}
      {!fastest && <span className="badge extra-time">{extra}</span>}
    </span>
    <strong className="card-title">{title}</strong>
    <span className="chips">
      {roles.includes('illumination') && fastest && <span>Supported illumination</span>}
      {roles.includes('fewest_turns') && title !== 'Fewer Turns' && <span><CornerDownRight /> Fewest Turns</span>}
      {route.main_road_share !== null && <span><RouteIcon /> {percentage(route.main_road_share)} main road</span>}
      {frontage != null && <span>{percentage(frontage)} near mapped venues</span>}
      {route.mapped_context && frontage == null && <span>Partial mapped coverage</span>}
      <span><CornerDownRight /> {route.turns} {route.turns === 1 ? 'turn' : 'turns'}</span>
      {!fastest && route.detour_pct !== null && <span>+{units(route.distance_m - baseline.distance_m)}
        {' · '}+{contextual ? route.detour_pct.toFixed(1) : Math.round(route.detour_pct)}% detour</span>}
    </span>
    {contextual && route.main_road_share != null && baseline.main_road_share != null
      && frontage != null && baseFrontage != null && <span className="route-note">
        Compared with fastest: {mappedChange('main roads', route.main_road_share - baseline.main_road_share)}
        {' · '}{mappedChange('mapped venue proximity', frontage - baseFrontage)}.
        {gap != null && baseGap != null && gap > baseGap + 10 && ' Longest mapped venue gap increases by ' + units(gap - baseGap) + '.'}
      </span>}
  </button>
}

export function TripPanel(props: Props) {
  const { endpoints, picking, comparison, selected } = props
  const showRoutes = Boolean(comparison?.routes.some((r) => r.distance_m > 0))
  return <form className={'trip-panel' + (showRoutes ? ' has-results' : '')} onSubmit={(event) => {
    event.preventDefault()
    props.onSearch()
  }}>
    <div className="sheet-handle" aria-hidden="true" />
    <div className="plan-intro"><h1>Plan your walk</h1><p>Compare walking routes with context.</p></div>
    <div className="trip-endpoints">
      {(['origin', 'destination'] as const).map((kind) => <LocationField key={kind} kind={kind}
        endpoint={endpoints[kind]} value={props.queries[kind]} places={props.places?.features ?? []}
        areaId={props.areaId} area={props.areaName} available={props.places?.inventory === 'partial'} loading={props.placesLoading}
        onEdit={(value) => props.onEdit(kind, value)} onSelect={(place) => props.onPlace(kind, place)}
        onPreview={props.onPreview} onClear={() => props.onClear(kind)} />)}
      <div className="endpoint-actions">
        <button type="button" className="text-button" aria-pressed={picking === 'origin'} onClick={() => props.onPick('origin')}>
          <MapPin size={14} /> Choose start on map</button>
        <button type="button" className="text-button" aria-pressed={picking === 'destination'} onClick={() => props.onPick('destination')}>
          <MapPin size={14} /> Choose end on map</button>
        <button type="button" className="text-button quiet" aria-label="Swap locations"
          disabled={!props.queries.origin && !props.queries.destination} onClick={props.onSwap}>
          <ArrowDownUp size={14} /> <span>Swap</span></button>
      </div>
    </div>
    <div className="trip-access-status">
      {(['origin', 'destination'] as const).map((kind) => {
        const endpoint = endpoints[kind]
        return endpoint?.method && <EndpointDetails key={kind} kind={kind} endpoint={endpoint}
          access={props.access[kind]} pending={props.checking[kind]} comparison={comparison}
          onChoose={(option) => props.onEntrance(kind, option)} onRestore={() => props.onRestore(kind)} />
      })}
    </div>
    <details className="settings" open={!showRoutes || !window.matchMedia('(max-width: 720px)').matches || undefined}>
      <summary className="settings-toggle"><Clock3 size={13} /> {props.scenario === 'evening' ? 'Evening' : 'Late Night'} <ChevronDown size={13} /></summary>
      <div className="settings-body">
        <fieldset><legend>Time of walk</legend><div className="time-options">
          <button type="button" aria-pressed={props.scenario === 'evening'} onClick={() => props.onScenario('evening')}><Sun size={15} /> Evening</button>
          <button type="button" aria-pressed={props.scenario === 'late_night'} onClick={() => props.onScenario('late_night')}><Moon size={15} /> Late Night</button>
        </div></fieldset>
        <label className="detour" htmlFor="detour"><span>Maximum detour</span><output>{props.detour}%</output></label>
        <input id="detour" type="range" min="0" max="30" step="1" value={props.detour}
          style={{ '--detour-fill': (props.detour / 30 * 100) + '%' } as CSSProperties}
          aria-valuetext={props.detour + ' percent'} onChange={(event) => props.onDetour(event.target.valueAsNumber)} />
      </div>
    </details>
    <button className="find" disabled={!props.ready || props.loading || !endpoints.origin || !endpoints.destination} type="submit">
      {props.loading ? <><LoaderCircle className="spin" size={17} /> Finding routes…</> : <>Find Routes <ArrowRight size={16} /></>}
    </button>
    {props.error && <p className="walk-error" role="alert"><Info size={16} /> {props.error}</p>}
    {comparison && props.canCompare && <button type="button" className="text-button"
      disabled={props.comparingOriginal} onClick={props.onCompare}>
      {props.comparingOriginal ? 'Comparing original place points…' : 'Compare with original place points'}
    </button>}
    {comparison && props.originalComparison && <AccessComparison current={comparison} original={props.originalComparison} />}
    {comparison && !showRoutes && <p className="walk-error" role="status"><Info size={16} /> {comparison.explanation}</p>}
    {comparison && showRoutes && <section className="route-results" aria-label="Available walking routes">
      <h2>Available walking routes <span>{comparison.routes.length} {comparison.routes.length === 1 ? 'option' : 'options'}</span></h2>
      {comparison.routes.map((route) => <RouteCard key={route.route_id} route={route} comparison={comparison}
        active={selected === route.route_id} select={() => props.onSelect(route.route_id)} />)}
      {(comparison.routes.length === 1 || comparison.reasons.includes('bounded_search_cap')) && <p className="route-note">
        {comparison.routes.length === 1 && 'Only one route qualified. '}
        {comparison.reasons.includes('bounded_search_cap') && 'Search was bounded. Other mapped walks may exist.'}
      </p>}
      {comparison.context_status && comparison.context_status !== 'offered' && <p className="route-note">
        {contextMessages[comparison.context_status]}
      </p>}
      {comparison.context_status === 'offered' && <p className="route-note">
        Venue proximity uses a partial map inventory within 35 m of the walk. Opening and access are unverified.
      </p>}
      {!comparison.illumination_winner && comparison.routes.some((r) => r.gate_failures.length || r.illumination.score === null) && <p className="lighting-note">
        <Info size={17} /><span><strong>Lighting unknown</strong>
          <br />Mapped route features and lighting evidence are shown separately.</span>
      </p>}
    </section>}
  </form>
}

function Detail({ term, children }: { term: string; children: ReactNode }) {
  return <div className="evidence-row"><dt>{term}</dt><dd>{children}</dd></div>
}

export function EvidencePanel({ route, comparison }: { route: Route; comparison: Comparison }) {
  const evidence = route.illumination
  const [start, end] = evidence.longest_insufficient
  const unknown = evidence.score === null || route.gate_failures.length > 0
  return <aside className="evidence" aria-label="Selected route evidence">
    <h2><Info size={19} /> {unknown ? 'Lighting unknown' : 'Illumination evidence'}</h2>
    <p>{unknown ? 'Verified nighttime observations are insufficient for this route.' : 'Experimental assessment based on qualifying observations.'}</p>
    <label className="coverage" htmlFor="coverage">Observation coverage <strong>{percentage(evidence.coverage)}</strong></label>
    <meter id="coverage" min="0" max="1" value={evidence.coverage} aria-label="Observation coverage" />
    <details>
      <summary>Evidence details <ChevronDown size={14} /></summary>
      <dl>
        <Detail term="Evidence sufficiency">{percentage(evidence.sufficiency)}</Detail>
        <Detail term="Supported illumination score">{evidence.score === null ? 'Unavailable' : evidence.score.toFixed(2)}</Detail>
        <Detail term="Policy uncertainty bounds">{evidence.bounds.map((n) => n.toFixed(2)).join('–')}</Detail>
        <Detail term="Weakest-window bounds">{evidence.weakest_bounds?.map((n) => n.toFixed(2)).join('–') ?? 'Unavailable'}</Detail>
        <Detail term="Weakest supported window">{evidence.weakest_supported
          ? metres(evidence.weakest_supported.start_m) + ' to ' + metres(evidence.weakest_supported.end_m)
            + ' · score ' + evidence.weakest_supported.score.toFixed(2) : 'Unavailable'}</Detail>
        <Detail term="Longest unsupported stretch">{metres(end - start)}</Detail>
        <Detail term="Observation dates">{evidence.observation_dates.join(', ') || 'Unavailable'}</Detail>
        <Detail term="Search">{comparison.candidates_examined} candidates · {comparison.search_stop.replaceAll('_', ' ')}</Detail>
        <Detail term="Mapped potential assistance">{route.mapped_places === null ? 'Inventory unavailable' : route.mapped_places.length + ' nearby entries'}
          {route.mapped_places && route.mapped_places.length > 0 && <ul>{route.mapped_places.map((place) =>
            <li key={place.entity_id}>{place.name ?? place.category.replaceAll('_', ' ')} · {metres(place.distance_m)} from route</li>)}</ul>}
          <p>{comparison.poi_inventory_note}</p></Detail>
        <Detail term="Source">{comparison.attribution.map((source) => source.split(' · https://')[0]).join(', ')}</Detail>
        <Detail term="Endpoint snaps">Origin {comparison.origin.snap_distance_m === null ? 'unavailable' : metres(comparison.origin.snap_distance_m)}
          {' · Destination '}{comparison.destination.snap_distance_m === null ? 'unavailable' : metres(comparison.destination.snap_distance_m)}</Detail>
      </dl>
    </details>
  </aside>
}
