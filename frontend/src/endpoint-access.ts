import { useEffect, useState } from 'react'
import { fetchPlaceAccess } from './api'
import type { PlaceAccess, Position, TripEndpoint } from './api'

export function usePlaceAccess(areaId: string, placeId: string | undefined) {
  const key = placeId ? areaId + '/' + placeId : null
  const [result, setResult] = useState<{ key: string; access: PlaceAccess | null } | null>(null)
  useEffect(() => {
    if (!key || !placeId) return
    const controller = new AbortController()
    fetchPlaceAccess(areaId, placeId, controller.signal)
      .then((access) => { if (!controller.signal.aborted) setResult({ key, access }) })
      .catch(() => { if (!controller.signal.aborted) setResult({ key, access: null }) })
    return () => controller.abort()
  }, [key, areaId, placeId])
  const current = result?.key === key ? result : null
  return { access: current?.access ?? null, pending: Boolean(key && !current) }
}

export function samePosition(first: Position, second: Position) {
  return first[0] === second[0] && first[1] === second[1]
}

export function resolveEndpoint(endpoint: TripEndpoint | null, access: PlaceAccess | null): TripEndpoint | null {
  if (!endpoint || endpoint.method !== 'approximate' || endpoint.useOriginal || !access?.preferred) return endpoint
  return { ...endpoint, position: access.preferred.position, method: access.preferred.source }
}

export function hasAdjustment(endpoint: TripEndpoint | null) {
  return Boolean(endpoint?.place && !samePosition(endpoint.position, endpoint.place.position))
}

export function entranceDraft(endpoint: TripEndpoint, access: PlaceAccess) {
  if (!endpoint.place || endpoint.method !== 'manual') return null
  return {
    place_id: endpoint.place.id,
    source_records: access.source_records,
    original_position: endpoint.place.position,
    entrance_position: endpoint.position,
    verification_status: 'pending_review',
    reviewed_on: new Date().toISOString().slice(0, 10),
    reason: 'Entrance selected on the map for local review.',
    provenance: 'User-selected point in the local SafetyNavigation preview.',
  }
}
