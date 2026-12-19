import type { Comparison, EndpointKey, EntranceOption, PlaceAccess, TripEndpoint } from './api'
import { entranceDraft, hasAdjustment } from './endpoint-access'

type Props = {
  kind: EndpointKey
  endpoint: TripEndpoint
  access: PlaceAccess | null
  pending: boolean
  comparison: Comparison | null
  onChoose: (option: EntranceOption) => void
  onRestore: () => void
}
const status = {
  approximate: 'Approximate place point',
  manual: 'Entrance selected on map',
  mapped_entrance: 'Mapped entrance',
  locally_reviewed: 'Locally reviewed entrance',
  mapped_access_path: 'Inferred access via mapped path',
  reported_road: 'Approximate approach on reported access road',
}

function downloadDraft(endpoint: TripEndpoint, access: PlaceAccess) {
  const draft = entranceDraft(endpoint, access)
  if (!draft) return
  const url = URL.createObjectURL(new Blob([JSON.stringify(draft, null, 2) + '\n'], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'entrance-review-draft.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function EndpointDetails({ kind, endpoint, access, pending, comparison, onChoose, onRestore }: Props) {
  if (!endpoint.method) return null
  const label = kind === 'origin' ? 'Start' : 'Destination'
  const approximate = endpoint.method === 'approximate'
  const snap = comparison ? comparison[kind].snap_distance_m : approximate ? access?.approximate_snap_m : null
  const warning = snap != null && snap >= (access?.snap_warning_m ?? 20)
  return <div className="endpoint-access" aria-label={label + ' access'}>
    <p role={warning ? 'status' : undefined}>
      <strong>{label} · {status[endpoint.method]}</strong>
      {pending ? ' · Checking entrance evidence…' : warning ? ' · Long snap, ' + Math.round(snap) + ' m' : ''}
    </p>
    {endpoint.method === 'reported_road' && <p>The route starts on the locally reported access road. The exact gate and connection to the property are unconfirmed.</p>}
    {endpoint.method === 'mapped_access_path' && <p>A mapped path connects here. The pedestrian entrance is unconfirmed.</p>}
    {warning && <p>The gap to the walking graph may cross private property or a barrier.</p>}
    {!pending && approximate && access?.fallback_issue && <p>
      {access.fallback_issue === 'multiple_options' ? 'Choose an access point below before routing.'
        : access.fallback_issue === 'mapped_barrier' || access.fallback_issue === 'building_intersection'
          ? 'The direct connection intersects mapped infrastructure. Choose a supported access point or adjust on the map.'
          : 'Choose an entrance on the map to route from this location.'}
    </p>}
    {!pending && approximate && !access?.fallback_issue && <p>
      {access?.options.length ? 'Choose an access point below, or adjust on the map.'
        : access && snap === null ? 'No unique walking snap within 60 m. Choose the entrance on the map.'
        : 'Pedestrian entrance unconfirmed. Adjust on the map if you know it.'}
    </p>}
    {!!access?.options.length && <div className="entrance-options">
      {access.options.map((option, i) => <button type="button" className="text-button"
        key={option.position.join(',')} onClick={() => onChoose(option)}>
        {access.options.length > 1 ? option.label + ' ' + (i + 1) : 'Use ' + option.label.toLowerCase()}
      </button>)}
    </div>}
    {endpoint.method === 'manual' && <div className="entrance-coordinates">
      <label>Captured {label.toLowerCase()} coordinates (lat, lon)
        <input aria-label={'Captured ' + label.toLowerCase() + ' coordinates'} readOnly
          value={endpoint.position[1].toFixed(7) + ', ' + endpoint.position[0].toFixed(7)}
          onFocus={(event) => event.currentTarget.select()} />
      </label>
      {endpoint.place && access?.source_records.length ? <button type="button" className="text-button"
        onClick={() => downloadDraft(endpoint, access)}>Download entrance review draft</button> : null}
    </div>}
    {hasAdjustment(endpoint) && !access?.fallback_issue && <button className="text-button quiet" type="button" onClick={onRestore}>Use original place point</button>}
  </div>
}

export function AccessComparison({ current, original }: { current: Comparison; original: Comparison }) {
  const before = original.routes[0]?.distance_m
  const after = current.routes[0]?.distance_m
  const changed = (['origin', 'destination'] as const).filter((key) =>
    current[key].original.some((coordinate, i) => coordinate !== original[key].original[i]))
  return <section className="endpoint-access" aria-label="Original endpoint comparison">
    <p><strong>Shortest walking distance</strong></p>
    <dl className="access-distance">
      <div><dt>Original place point</dt><dd>{before === undefined ? 'No mapped route' : Math.round(before) + ' m'}</dd></div>
      <div><dt>Selected endpoint</dt><dd>{after === undefined ? 'No mapped route' : Math.round(after) + ' m'}</dd></div>
    </dl>
    {changed.map((key) => {
      const first = original[key].snap_distance_m
      const second = current[key].snap_distance_m
      return <p key={key}>{key === 'origin' ? 'Start' : 'Destination'} snap · {first === null ? 'unavailable' : first.toFixed(1) + ' m'}
        {' → '}{second === null ? 'unavailable' : second.toFixed(1) + ' m'}</p>
    })}
    <p>The gray dashed route uses the original place point. Thin dotted connectors show position offsets.</p>
  </section>
}
