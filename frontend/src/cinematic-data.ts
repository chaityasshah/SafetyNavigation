export type Point = [number, number]
export type Bounds = [number, number, number, number]
export type FilmRoute = {
  id: string
  length: number
  mainRoad: number
  venueShare: number
  coordinates: Point[]
  arterial: Point[][]
}
export type City = {
  pair: string
  detourCap: number
  bounds: Bounds
  roads: [number, Point[]][]
  nodes: Point[]
  buildings: Point[][][]
  venues: [Point, number][]
  environment: { bounds: Bounds; width: number; values: string }
  routes: [FilmRoute, FilmRoute]
}

export const CITY_URL = '/cinematic/vesu-f037.json'
export const BLUE = '#007BA7'
export const ROSE = '#FF2D95'
export const clamp = (t: number) => Math.max(0, Math.min(1, t))
export const ease = (value: number) => {
  const t = clamp(value)
  return t * t * (3 - 2 * t)
}
export const span = (value: number, from: number, to: number) => ease((value - from) / (to - from))
export const mix = (a: number, b: number, t: number) => a + (b - a) * t
