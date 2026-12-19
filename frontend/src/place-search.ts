import type { Place } from './api'

export const placeGroups = {
  shops: { label: 'Shops & supermarkets', color: '#75d0db' },
  food: { label: 'Food & cafÃ©s', color: '#efaf75' },
  health: { label: 'Hospitals, clinics & pharmacies', color: '#f9a8ce' },
  police: { label: 'Police facilities', color: '#a7b9ff' },
  other: { label: 'Other mapped places', color: '#a7cea5' },
}
export type PlaceGroup = keyof typeof placeGroups

export function placeGroup(category: string): PlaceGroup {
  if (['shop', 'supermarket', 'convenience', 'commercial_complex'].includes(category)) return 'shops'
  if (['food_drink', 'food_drink_market', 'restaurant', 'cafe'].includes(category)) return 'food'
  if (['hospital', 'clinic', 'pharmacy'].includes(category)) return 'health'
  if (category === 'police') return 'police'
  return 'other'
}

const labels: Record<string, string> = {
  food_drink: 'Food & drink', food_drink_market: 'Food, drink or market', shop: 'Shop',
  supermarket: 'Supermarket', clinic: 'Clinic', hospital: 'Hospital', pharmacy: 'Pharmacy',
  transit: 'Transit landmark', junction: 'Mapped junction', entrance: 'Mapped entrance',
  residential: 'Residential property', named_property: 'Mapped property name Â· use unverified', building: 'Mapped building', address: 'Mapped address',
  street: 'Mapped street', neighbourhood: 'Neighbourhood',
  commercial_complex: 'Commercial complex', school: 'School', college: 'College or university',
  other_commercial: 'Other commercial establishment', landmark: 'Public landmark', convenience: 'Convenience store',
  police: 'Police facility', fuel: 'Fuel station', public_facility: 'Public facility',
}

export function placeCategory(category: string) {
  return labels[category] ?? category.replaceAll('_', ' ')
}

export function placeSources(sources: string[]) {
  return sources.map((source) => ({ osm: 'OpenStreetMap', overture: 'Overture Maps', alltheplaces: 'AllThePlaces', foursquare: 'Foursquare Open Source Places' })[source] ?? source).join(' Â· ')
}

const normalized = (text: string) => text.normalize('NFKD').replace(/(?![\u0a80-\u0aff])\p{M}/gu, '')
  .toLowerCase().replace(/[^\p{L}\p{N}\u0a80-\u0aff]+/gu, ' ').trim()

function editDistance(a: string, b: string) {
  let previous = Array.from({ length: b.length + 1 }, (_, i) => i)
  let older = previous
  for (let i = 1; i <= a.length; i++) {
    const current = [i]
    for (let j = 1; j <= b.length; j++) {
      const value = Math.min(previous[j] + 1, current[j - 1] + 1,
        previous[j - 1] + Number(a[i - 1] !== b[j - 1]))
      const transposed = i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]
      current.push(transposed ? Math.min(value, older[j - 2] + 1) : value)
    }
    older = previous
    previous = current
  }
  return previous[b.length]
}

function wordRank(query: string, word: string) {
  if (word === query) return 0
  if (word.startsWith(query)) return 1
  if (word.includes(query)) return 2
  const limit = query.length >= 8 ? 2 : query.length >= 4 ? 1 : 0
  if (!limit || Math.abs(query.length - word.length) > limit) return Infinity
  const distance = editDistance(query, word)
  return distance <= limit ? 3 + distance : Infinity
}

const variants: Record<string, string> = {
  apt: 'apartment', apts: 'apartment', apartments: 'apartment',
  soc: 'society', chs: 'society', towers: 'tower', rd: 'road', st: 'street',
}
const canonical = (value: string) => normalized(value).split(' ').map((word) => variants[word] ?? word).join(' ')
const residentialTerms = new Set(['society', 'residency', 'residence', 'heights', 'enclave', 'apartment', 'tower'])

export function searchPlaces(places: Place[], text: string, limit = 7) {
  const query = canonical(text).slice(0, 100)
  if (!query) return []
  const terms = query.split(' ')
  return places.flatMap((place) => {
    const name = place.properties.name && canonical(place.properties.name)
    if (!name) return []
    const address = canonical(place.properties.address ?? '')
    const aliases = (place.properties.aliases ?? []).map(canonical)
    const titles = [name, ...aliases]
    const searchable = (values: string[]) => values.join(' ').split(' ')
    const match = (words: string[]) => terms.reduce((sum, term) => {
      if (terms.length > 1 && term.length >= 4 && ['residential', 'named_property'].includes(place.properties.category)
        && residentialTerms.has(term) && words.some((word) => residentialTerms.has(word))) return sum + 3
      return sum + Math.min(...words.map((word) => wordRank(term, word)))
    }, 0)
    const title = titles.includes(query) ? -12 : titles.some((value) => value.startsWith(query)) ? -10
      : titles.some((value) => value.includes(query)) ? -8 : match(searchable(titles))
    const addressMatch = address === query ? -9 : address.startsWith(query) ? -5
      : address.includes(query) ? -3 : 10 + match(searchable([...titles, address, canonical(placeCategory(place.properties.category))]))
    const rank = Math.min(title, addressMatch)
    return Number.isFinite(rank) ? [{ place, rank, name }] : []
  }).sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name)
    || a.place.properties.entity_id.localeCompare(b.place.properties.entity_id))
    .slice(0, limit).map((row) => row.place)
}

export function placeName(place: Place) {
  return place.properties.name ?? 'Mapped ' + placeCategory(place.properties.category).toLowerCase()
}
