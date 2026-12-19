import {
  BoxGeometry, Color, CylinderGeometry, DoubleSide, Group, IcosahedronGeometry, InstancedMesh,
  Mesh, MeshBasicMaterial, MeshStandardMaterial, Object3D, PlaneGeometry, ShaderMaterial, Vector3,
} from 'three'
import type { City, Point } from './cinematic-data'
import { along } from './cinematic-geometry'

const hash = (x: number, z: number) => {
  const n = Math.sin(x * .74 + z * .38) * 8731.439
  return n - Math.floor(n)
}

function areaBounds(ring: Point[]) {
  const points = ring.map(p => p[0])
  const north = ring.map(p => p[1])
  return [Math.min(...points), Math.min(...north), Math.max(...points), Math.max(...north)]
}

export function makeStudioDetails(city: City, focus: Vector3) {
  const group = new Group()
  const shells = city.buildings.map(ring => areaBounds(ring[0]))
  const available = (x: number, z: number, gap = 1.15) =>
    !shells.some(([left, top, right, bottom]) =>
      x + gap > left && x - gap < right && z + gap > top && z - gap < bottom)
  const fixtures: { p: Vector3; yaw: number }[] = []
  const planters: Vector3[] = []
  for (const [tier, road] of city.roads) {
    if (tier < 1) continue
    const length = road.slice(1).reduce((n, [x, z], i) => n + Math.hypot(x - road[i][0], z - road[i][1]), 0)
    if (length < 14) continue
    for (let d = 12; d < length - 2; d += tier === 2 ? 31 : 44) {
      const sample = along(road, d)
      if (sample.distanceTo(focus) > 345) continue
      const direction = along(road, d + 1).sub(sample).normalize()
      const normal = new Vector3(direction.z, 0, -direction.x)
      const side = hash(sample.x, sample.z) > .46 ? 1 : -1
      const position = sample.clone().addScaledVector(normal, side * (tier === 2 ? 7.7 : 4.3))
      if (!available(position.x, position.z, .35)) continue
      fixtures.push({ p: position, yaw: Math.atan2(normal.z * side, -normal.x * side) })
      if (hash(sample.z, sample.x) > .65) {
        const tree = position.clone().addScaledVector(direction, 6.2)
        if (available(tree.x, tree.z, 1.9)) planters.push(tree)
      }
    }
  }
  const stem = new MeshStandardMaterial({ color: '#66706f', metalness: .59, roughness: .42 })
  const tip = new MeshBasicMaterial({ color: '#ffd18e' })
  const stand = new Object3D()
  const post = new InstancedMesh(new CylinderGeometry(.095, .17, 7.1, 5), stem, fixtures.length)
  const arm = new InstancedMesh(new BoxGeometry(2.15, .17, .22), stem, fixtures.length)
  const housing = new InstancedMesh(new BoxGeometry(.85, .16, .37), tip, fixtures.length)
  const scatter = new ShaderMaterial({
    side: DoubleSide, transparent: true, depthWrite: false, uniforms: { amount: { value: 1 } },
    vertexShader: `
      varying vec2 st;
      void main() {
        st = uv;
        gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position,1.);
      }
    `,
    fragmentShader: `
      uniform float amount;
      varying vec2 st;
      void main() {
        float r = length((st-.5) * 2.);
        float falloff = max(0.,1.-r);
        gl_FragColor=vec4(.93,.53,.22,falloff*falloff*.42*amount);
        #include <colorspace_fragment>
      }
    `,
  })
  const lightPlane = new PlaneGeometry(23, 23)
  lightPlane.rotateX(-Math.PI / 2)
  const pools = new InstancedMesh(lightPlane, scatter, fixtures.length)
  fixtures.forEach(({ p, yaw }, i) => {
    stand.position.copy(p).setY(3.55)
    stand.rotation.y = yaw
    stand.updateMatrix(); post.setMatrixAt(i, stand.matrix)
    const inward = new Vector3(Math.cos(yaw), 0, -Math.sin(yaw))
    stand.position.copy(p).addScaledVector(inward, .8).setY(7.0)
    stand.updateMatrix(); arm.setMatrixAt(i, stand.matrix)
    stand.position.copy(p).addScaledVector(inward, 1.86).setY(6.97)
    stand.updateMatrix(); housing.setMatrixAt(i, stand.matrix)
    stand.position.copy(p).addScaledVector(inward, 3.1).setY(.225)
    stand.updateMatrix(); pools.setMatrixAt(i, stand.matrix)
  })
  group.add(post, arm, housing, pools)

  const foliage = new MeshStandardMaterial({ color: '#cbd4c1', roughness: .94 })
  const wood = new MeshStandardMaterial({ color: '#6e6656', roughness: .94 })
  const trunk = new InstancedMesh(new CylinderGeometry(.19, .26, 5.1, 6), wood, planters.length)
  const canopy = new InstancedMesh(new IcosahedronGeometry(2.45, 1), foliage, planters.length * 3)
  const square = new InstancedMesh(new BoxGeometry(3.4, .35, 3.4), new MeshStandardMaterial({
    color: '#929081', roughness: .92,
  }), planters.length)
  const leaves = ['#526748', '#354436', '#64745b'].map(color => new Color(color))
  planters.forEach((p, i) => {
    stand.scale.setScalar(1)
    stand.position.copy(p).setY(2.65)
    stand.updateMatrix(); trunk.setMatrixAt(i, stand.matrix)
    stand.position.copy(p).setY(.39)
    stand.updateMatrix(); square.setMatrixAt(i, stand.matrix)
    for (let j = 0; j < 3; j++) {
      const angle = (j + i * .21) * 2.1
      stand.position.copy(p).add(new Vector3(Math.cos(angle) * 1.32, 5 + j * .6, Math.sin(angle) * 1.3))
      stand.scale.setScalar(.73 + hash(p.x + j, p.z) * .65)
      stand.updateMatrix()
      canopy.setMatrixAt(i * 3 + j, stand.matrix)
      canopy.setColorAt(i * 3 + j, leaves[j])
    }
  })
  group.add(trunk, canopy, square)

  const awnings = city.buildings.flatMap(([ring]) => {
    const edge = ring.slice(1).map((point,i) => {
      const previous = ring[i]
      const center = new Vector3((point[0]+previous[0])/2, 2.7, (point[1]+previous[1])/2)
      const span = Math.hypot(point[0]-previous[0],point[1]-previous[1])
      return {center, span, angle:Math.atan2(previous[1]-point[1],point[0]-previous[0])}
    }).filter(({center,span}) => center.distanceTo(focus)<93 && span>4.9)
    return edge.slice(0,2)
  })
  const trim = new InstancedMesh(new BoxGeometry(1, .23, .95),
    new MeshStandardMaterial({color:'#c69462',roughness:.78}), awnings.length)
  awnings.forEach(({center,span,angle}, i) => {
    stand.position.copy(center)
    stand.rotation.y = angle
    stand.scale.set(Math.min(6.8, span*.72),1,1)
    stand.updateMatrix()
    trim.setMatrixAt(i,stand.matrix)
  })
  group.add(trim)

  // An off-axis studio backdrop outside the mapped display frame catches the warm key.
  const floor = new Mesh(new PlaneGeometry(4800, 4800), new MeshStandardMaterial({
    color: '#111b2b', roughness: .93, metalness: .05,
  }))
  floor.rotation.x = -Math.PI / 2
  floor.position.y = -8
  return { group, floor, scatter }
}
