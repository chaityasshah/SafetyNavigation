import { LocateFixed, MapPin, ScanLine, X } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { EXPANDED_AREA, searchExpandedPlaces } from './api'
import type { EndpointKey, Place, TripEndpoint } from './api'
import { PlaceIcon } from './PlaceIcon'
import { placeCategory, placeName, searchPlaces } from './place-search'

type Props = {
  kind: EndpointKey
  endpoint: TripEndpoint | null
  value: string
  places: Place[]
  areaId: string
  area: string
  loading: boolean
  available: boolean
  onEdit: (text: string) => void
  onSelect: (place: Place) => void
  onPreview: (place: Place) => void
  onClear: () => void
}

export function LocationField({ kind, endpoint, value, places, areaId, area, loading, available, onEdit, onSelect, onPreview, onClear }: Props) {
  const [open, setOpen] = useState(false)
  const [remote, setRemote] = useState<{ query: string; matches: Place[]; failed: boolean } | null>(null)
  const [active, setActive] = useState(-1)
  const id = useId()
  const label = kind === 'origin' ? 'From' : 'To'
  const placeholder = kind === 'origin' ? 'Enter starting location' : 'Enter destination'
  const expanded = open && value.trim().length > 0 && !endpoint
  const remoteSearch = areaId === EXPANDED_AREA
  const query = value.trim()
  const current = remote?.query === query ? remote : null
  const remotePending = remoteSearch && expanded && query.length >= 2 && !current
  const suggestions = !expanded ? [] : remoteSearch ? current?.matches ?? [] : searchPlaces(places, value)
  useEffect(() => {
    if (!remoteSearch || !expanded || query.length < 2) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      searchExpandedPlaces(query, controller.signal)
        .then((data) => { if (!controller.signal.aborted) setRemote({ query, matches: data.features, failed: false }) })
        .catch(() => { if (!controller.signal.aborted) setRemote({ query, matches: [], failed: true }) })
    }, 180)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [expanded, query, remoteSearch])
  const listVisible = expanded && suggestions.length > 0
  const selectedIndex = Math.min(active, suggestions.length - 1)

  useEffect(() => {
    if (selectedIndex >= 0) document.getElementById(id + '-' + selectedIndex)?.scrollIntoView({ block: 'nearest' })
  }, [id, selectedIndex])

  function choose(place: Place) {
    setOpen(false)
    setActive(-1)
    onSelect(place)
    document.getElementById(id)?.blur()
  }

  return <div className={'endpoint location-field' + (expanded ? ' autocomplete-open' : '')}>
    <div className="endpoint-input">
      {kind === 'origin' ? <LocateFixed size={19} aria-hidden="true" /> : <MapPin size={19} aria-hidden="true" />}
      <label htmlFor={id}><small>{label}</small>
        <input id={id} name={kind} value={value} placeholder={placeholder} aria-label={placeholder}
          role="combobox" aria-autocomplete="list" autoComplete="off" maxLength={100} spellCheck={false}
          aria-expanded={listVisible} aria-controls={listVisible ? id + '-options' : undefined}
          aria-activedescendant={selectedIndex >= 0 ? id + '-' + selectedIndex : undefined}
          onChange={(event) => { setActive(-1); setOpen(true); onEdit(event.target.value) }}
          onFocus={() => setOpen(true)}
          onBlur={() => { setOpen(false); setActive(-1) }}
          onKeyDown={(event) => {
            if (event.key === 'Escape' && expanded) {
              event.preventDefault()
              setOpen(false)
              setActive(-1)
            } else if (event.key === 'ArrowRight' && selectedIndex >= 0) {
              event.preventDefault()
              onPreview(suggestions[selectedIndex])
            } else if (event.key === 'Enter' && expanded) {
              event.preventDefault()
              if (selectedIndex >= 0) choose(suggestions[selectedIndex])
            } else if (['ArrowDown', 'ArrowUp'].includes(event.key) && suggestions.length) {
              event.preventDefault()
              setActive(event.key === 'ArrowDown'
                ? (selectedIndex + 1) % suggestions.length
                : selectedIndex < 1 ? suggestions.length - 1 : selectedIndex - 1)
            }
          }} />
      </label>
    </div>
    {value && <button type="button" className="clear quiet" aria-label={'Clear ' + kind} onClick={() => {
      setOpen(false)
      setActive(-1)
      onClear()
      document.getElementById(id)?.focus()
    }}><X size={14} /></button>}
    {expanded && (listVisible
      ? <div id={id + '-options'} className="suggestions" role="listbox" aria-label={label + ' suggestions'}>
        {suggestions.map((place, i) => <div className="suggestion-row" key={place.properties.entity_id}>
          <button id={id + '-' + i}
          type="button" role="option" tabIndex={-1} aria-selected={i === selectedIndex}
          onMouseDown={(event) => event.preventDefault()} onClick={() => choose(place)}>
          <PlaceIcon category={place.properties.category} />
          <span className="suggestion-copy"><strong>{placeName(place)}</strong>
            <span>{[placeCategory(place.properties.category), place.properties.address,
              remoteSearch ? place.properties.location_hint : !place.properties.address ? area : null]
              .filter(Boolean).join(' \u00b7 ')}</span></span>
          </button>
          {remoteSearch && <button type="button" className="suggestion-preview"
            aria-label={'Preview ' + placeName(place) + ' on map'}
            onMouseDown={(event) => event.preventDefault()} onClick={() => onPreview(place)}>
            <ScanLine size={15} aria-hidden="true" />
          </button>}
        </div>)}
      </div>
      : <p role="status" className="suggestions empty-suggestions">
        {remoteSearch && expanded && query.length < 2 ? 'Type at least two characters.'
          : loading || remotePending ? 'Searching local places…'
          : current?.failed || (!remoteSearch && !available) ? 'Local place search is unavailable for this pilot.'
          : 'No matching place or address in this pilot.'}
      </p>)}
  </div>
}
