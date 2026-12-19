import {
  BufferGeometry, Color, Float32BufferAttribute, ShapeUtils, Vector2, Vector3,
} from 'three'
import type { Point } from './cinematic-data'

export function ribbon(lines: Point[][], halfWidth: number, lift = 0) {
  const vertices: number[] = []
  const distances: number[] = []
  let total = 0
  for (const line of lines) {
    const points = line.filter(([x, z], n) => !n || x !== line[n - 1][0] || z !== line[n - 1][1])
    if (points.length < 2) continue
    const normal = (a: Point, b: Point) => new Vector2(a[1] - b[1], b[0] - a[0]).normalize()
    const sides = points.map((point, n) => {
      const a = n ? normal(points[n - 1], point) : normal(point, points[n + 1])
      const b = n < points.length - 1 ? normal(point, points[n + 1]) : a
      const miter = a.clone().add(b).normalize()
      if (!miter.lengthSq()) miter.copy(a)
      const distance = halfWidth / Math.max(.55, miter.dot(b))
      return [-1, 1].map(sign => [point[0] + miter.x * distance * sign, lift, point[1] + miter.y * distance * sign])
    })
    for (let i = 1; i < points.length; i++) {
      const length = Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
      const end = total + length
      const [a, b] = sides[i - 1]
      const [c, d] = sides[i]
      vertices.push(...a, ...b, ...c, ...b, ...d, ...c)
      distances.push(total, total, end, total, end, end)
      total = end
    }
  }
  const geometry = new BufferGeometry()
  geometry.setAttribute('position', new Float32BufferAttribute(vertices, 3))
  geometry.setAttribute('meters', new Float32BufferAttribute(distances, 1))
  return { geometry, total }
}

const seed = (x: number, y: number) => {
  const value = Math.sin(x * 127.1 + y * 331.7) * 43864.83
  return value - Math.floor(value)
}

export function buildingsGeometry(footprints: Point[][][]) {
  const positions: number[] = []
  const walls: number[] = []
  const surface: number[] = []
  const colours: number[] = []
  const wallColours = ['#a29b88', '#c0af94', '#8d9d9c', '#a58773', '#c4bcaa', '#767f81'].map(value => new Color(value))

  for (const footprint of footprints) {
    const rings = footprint.map(ring => ring.slice(0, -1).map(([x, z]) => new Vector2(x, z)))
    const outline = rings[0]
    const [x, z] = [outline[0].x, outline[0].y]
    const phase = seed(x, z)
    const size = Math.abs(ShapeUtils.area(outline))
    const height = 3.15 * Math.min(14, 1 + Math.floor(Math.sqrt(size) * (.10 + phase ** 2 * .22)))
    const colour = wallColours[Math.floor(phase * wallColours.length)]
    const vertex = (p: Vector2, y: number, u: number, type: number, facing: number) => {
      positions.push(p.x, y, p.y)
      walls.push(u, y, phase)
      surface.push(type, facing)
      colours.push(colour.r, colour.g, colour.b)
    }
    const roofTriangles = ShapeUtils.triangulateShape(outline, rings.slice(1))
    const points = rings.flat()
    for (const triangle of roofTriangles) {
      for (const i of triangle) vertex(points[i], height, 0, 1, 1)
    }
    for (const ring of rings) {
      let offset = 0
      for (let i = 0; i < ring.length; i++) {
        const a = ring[i], b = ring[(i + 1) % ring.length]
        const length = a.distanceTo(b)
        if (length < .005) continue
        const normal = new Vector2(a.y - b.y, b.x - a.x).normalize()
        const facing = .37 + .63 * Math.max(0, normal.dot(new Vector2(.82, -.57)))
        const next = offset + length
        vertex(a, 0, offset, 0, facing); vertex(b, 0, next, 0, facing)
        vertex(a, height, offset, 0, facing); vertex(b, 0, next, 0, facing)
        vertex(b, height, next, 0, facing); vertex(a, height, offset, 0, facing)
        offset = next
      }
    }
  }
  const geometry = new BufferGeometry()
  geometry.setAttribute('position', new Float32BufferAttribute(positions, 3))
  geometry.setAttribute('facade', new Float32BufferAttribute(walls, 3))
  geometry.setAttribute('surface', new Float32BufferAttribute(surface, 2))
  geometry.setAttribute('tint', new Float32BufferAttribute(colours, 3))
  return geometry
}

export function along(line: Point[], distance: number) {
  let remaining = distance
  for (let i = 1; i < line.length; i++) {
    const [x, z] = line[i - 1]
    const [nextX, nextZ] = line[i]
    const length = Math.hypot(nextX - x, nextZ - z)
    if (length && remaining <= length) {
      const fraction = remaining / length
      return new Vector3(x + fraction * (nextX - x), 0, z + fraction * (nextZ - z))
    }
    remaining -= length
  }
  const last = line[line.length - 1]
  return new Vector3(last[0], 0, last[1])
}
