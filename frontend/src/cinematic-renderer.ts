import {
  BoxGeometry, CircleGeometry, Color, DataTexture, DirectionalLight, DoubleSide, FogExp2, HemisphereLight,
  Group, InstancedMesh, Mesh, MeshBasicMaterial, NearestFilter, Object3D, PerspectiveCamera,
  PlaneGeometry, RGBAFormat, RingGeometry, Scene, ShaderMaterial, SRGBColorSpace,
  Vector3, WebGLRenderer,
} from 'three'
import { along, buildingsGeometry, ribbon } from './cinematic-geometry'
import { makeStudioDetails } from './cinematic-studio'
import { BLUE, ROSE, mix, span } from './cinematic-data'
import type { City, Point } from './cinematic-data'

const shaderFog = `
  vec3 haze(vec3 source, float depth, vec3 fog, float density) {
    float air = 1.0 - exp(-pow(depth * density, 1.35));
    return mix(source, fog, air);
  }
`

function makeBuildings(data: City) {
  const material = new ShaderMaterial({
    side: DoubleSide,
    uniforms: {
      flatten: { value: 0 }, nightMap: { value: 0 }, fogTint: { value: new Color('#203145') }, density: { value: .0005 },
    },
    vertexShader: `
      attribute vec3 facade;
      attribute vec2 surface;
      attribute vec3 tint;
      uniform float flatten;
      varying vec3 vFacade, vTint, vLocal;
      varying vec2 vSurface;
      varying float vDepth;
      void main() {
        vFacade = facade;
        vTint = tint;
        vSurface = surface;
        vLocal = position;
        vec3 place = vec3(position.x, max(.1, position.y * (1.0 - flatten * .985)), position.z);
        vec4 eye = modelViewMatrix * vec4(place, 1.0);
        vDepth = -eye.z;
        gl_Position = projectionMatrix * eye;
      }
    `,
    fragmentShader: `
      varying vec3 vFacade, vTint, vLocal;
      varying vec2 vSurface;
      varying float vDepth;
      uniform float flatten, density, nightMap;
      uniform vec3 fogTint;
      ${shaderFog}
      float noise(vec2 p) { return fract(sin(dot(p, vec2(42.62, 13.31))) * 43671.328); }
      void main() {
        float tower = floor(vFacade.z * 1024. + .5) / 1024.;
        vec2 unit = vec2(vFacade.x / (3.0 + tower * 1.5), vFacade.y / 3.15);
        vec2 cell = fract(unit);
        vec2 opening = abs(cell - vec2(.5,.52));
        float recess = step(max(opening.x*.85,opening.y), .33);
        float pane = step(max(opening.x*.85,opening.y), .255);
        float frames = step(abs(cell.x-.5),.018) + step(abs(cell.y-.59),.013);
        float cornice = step(.86, cell.y);
        float groundFloor = 1.-step(1.0,unit.y);
        float masonry = .92 + .13 * noise(floor(vLocal.xz * 2.2) + floor(vLocal.y * 6.));
        float foundation = .45 + .55 * smoothstep(0.,2.1,vLocal.y);
        float warm = .20 + vSurface.y * .67;
        vec3 concrete = vTint * (vec3(.66,.79,.95) + vec3(.64,.36,.09)*warm);
        concrete *= (1.12 + cornice * .27) * (.51 + vSurface.y*.60) * foundation * masonry;
        float lit = step(.74,noise(floor(unit) + tower * 146.3));
        vec3 glass = mix(vec3(.018,.033,.047) + vec3(.05,.08,.10)*(1.-cell.y),
                         vec3(.97,.53,.19)*(1.03+groundFloor*.47),lit);
        vec3 wall = mix(concrete, concrete * .46, recess);
        wall = mix(wall, glass, pane * (1.-min(frames,1.)*.9));
        float awning = groundFloor * step(.88,cell.y)*step(.08,cell.x)*step(cell.x,.92);
        wall = mix(wall, mix(vec3(.18,.085,.044), vec3(.10,.20,.19), tower), awning * .68);
        float seams = step(.954,fract(vLocal.x * .18)) * .09;
        float roofGrain = .94 + .11 * noise(floor(vLocal.xz * 1.36));
        vec3 roof = vTint * (1.04 + seams) * roofGrain;
        vec3 physical = mix(wall,roof,vSurface.x);
        vec3 mapTint = mix(vec3(.56,.55,.49),vec3(.73,.71,.63),tower);
        mapTint = mix(mapTint, mix(vec3(.045,.088,.11),vec3(.095,.141,.17),tower),nightMap);
        vec3 result = mix(physical,mapTint,flatten);
        gl_FragColor = vec4(haze(result, vDepth, fogTint, density), 1.0);
        #include <colorspace_fragment>
      }
    `,
  })
  return new Mesh(buildingsGeometry(data.buildings), material)
}

function makeRoute(points: Point[], color: string, width: number, height: number) {
  const { geometry, total } = ribbon([points], width, height)
  const material = new ShaderMaterial({
    side: DoubleSide,
    uniforms: { paint: { value: new Color(color) }, extent: { value: 0 } },
    vertexShader: `
      attribute float meters;
      varying float vMeters;
      void main() {
        vMeters = meters;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
      }
    `,
    fragmentShader: `
      uniform vec3 paint;
      uniform float extent;
      varying float vMeters;
      void main() {
        if(vMeters > extent) discard;
        gl_FragColor = vec4(paint,1.);
        #include <colorspace_fragment>
      }
    `,
  })
  const mesh = new Mesh(geometry, material)
  mesh.visible = false
  return { mesh, total, update(value: number) {
    mesh.visible = value > 0
    material.uniforms.extent.value = total * value
  } }
}

function basic(color: string, opacity = 1) {
  return new MeshBasicMaterial({
    color, side: DoubleSide, transparent: opacity !== 1, opacity, depthWrite: opacity === 1,
  })
}

function stripes(lines: Point[][], width: number, color: string, height: number, opacity = 1) {
  return new Mesh(ribbon(lines, width, height).geometry, basic(color, opacity))
}

function plane(bounds: City['bounds'], material: MeshBasicMaterial, height = 0) {
  const [x, z, right, bottom] = bounds
  const mesh = new Mesh(new PlaneGeometry(right - x, bottom - z), material)
  mesh.rotation.x = -Math.PI / 2
  mesh.position.set((x + right) / 2, height, (z + bottom) / 2)
  return mesh
}

function landCover(data: City) {
  const { bounds, width, values } = data.environment
  const colors = [
    '#14546c', '#38796d', '#647751', '#399c94', '#937252',
    '#978337', '#766573', '#80756c', '#adafc3', '#0a1822',
  ].map(hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)))
  const raster = new Uint8Array(values.length * 4)
  const height = values.length / width
  for (let i = 0; i < values.length; i++) {
    const column = i % width
    const row = Math.floor(i / width)
    const target = ((height - 1 - row) * width + column) * 4
    const category = Number(values[i])
    raster.set([...colors[category], category === 9 ? 0 : 255], target)
  }
  const texture = new DataTexture(raster, width, height, RGBAFormat)
  texture.colorSpace = SRGBColorSpace
  texture.magFilter = NearestFilter
  texture.needsUpdate = true
  const material = basic('#ffffff', .001)
  material.map = texture
  const layer = plane(bounds, material, .25)
  return { layer, material, texture }
}

function pins(points: Point[], color: string, size: number) {
  const material = basic(color, .01)
  const geometry = new CircleGeometry(size, 9)
  geometry.rotateX(-Math.PI / 2)
  const mesh = new InstancedMesh(geometry, material, points.length)
  const point = new Object3D()
  points.forEach(([x, z], i) => {
    point.position.set(x, 0, z)
    point.updateMatrix()
    mesh.setMatrixAt(i, point.matrix)
  })
  return { mesh, material }
}

function focusPath(data: City) {
  // The chosen F037 camera rail is a 54 m facade-lined mapped street in the compact district.
  const start: Point = [440.67, -211.81]
  const end: Point = [397.60, -179.29]
  const at = ([x, z]: Point, [px, pz]: Point) => Math.hypot(x - px, z - pz) < .035
  for (const [, road] of data.roads) {
    if (at(road[0], start) && at(road.at(-1)!, end)) return road
    if (at(road[0], end) && at(road.at(-1)!, start)) return [...road].reverse()
  }
  return data.routes[1].coordinates
}

export function createCityFilm(canvas: HTMLCanvasElement, data: City) {
  const renderer = new WebGLRenderer({ canvas, alpha: false, antialias: true, powerPreference: 'low-power' })
  const context = renderer.getContext()
  const debug = context.getExtension('WEBGL_debug_renderer_info')
  const device = debug ? String(context.getParameter(debug.UNMASKED_RENDERER_WEBGL)) : 'Unreported'
  const software = /swiftshader|software|llvmpipe|warp/i.test(device)
  canvas.dataset.graphics = device
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, software ? .82 :
    matchMedia('(max-width: 720px)').matches ? 1.05 : 1.4))
  renderer.outputColorSpace = SRGBColorSpace
  const scene = new Scene()
  const camera = new PerspectiveCamera(44, 1, 1, 4700)
  const cobalt = new Color('#111b2b'), mist = new Color('#354159'), map = new Color('#e9e3d4')
  const key = new DirectionalLight('#ffd3a0', 2.45)
  key.position.set(-410, 320, 210)
  scene.add(key, new HemisphereLight('#bccde6', '#665547', 1.67))
  scene.background = cobalt.clone()
  scene.fog = new FogExp2(cobalt, .00055)
  const [x, z, right, bottom] = data.bounds
  const plateBounds: City['bounds'] = [x + 85, z + 90, right - 85, bottom - 90]
  const plateOutline: Point[] = [
    [plateBounds[0], plateBounds[1]], [plateBounds[2], plateBounds[1]],
    [plateBounds[2], plateBounds[3]], [plateBounds[0], plateBounds[3]],
    [plateBounds[0], plateBounds[1]],
  ]
  const guides = ['#77bacb', '#99b9af', '#d0b68a', '#a8ddd2', '#c8eff3'].map(color => {
    const marker = stripes([plateOutline], 1.85, color, 0, .01)
    scene.add(marker)
    return marker
  })
  const rim = 6
  const altitudes = [0, 137, 279, 417, 566]
  const slabColours = ['#345c65', '#d0c4ae', '#eee4cd', '#aa7751', '#243c4b']
  const slabs = slabColours.map(color => {
    const slab = plane(plateBounds, basic(color, .01))
    scene.add(slab)
    return slab
  })
  const ground = plane([x-rim, z-rim, right+rim, bottom+rim], basic('#5a5650'), -.025)
  const base = new Mesh(new BoxGeometry(right - x + rim*2, 8, bottom - z + rim*2), basic('#333b44'))
  base.position.y = -4.1
  scene.add(base, ground)

  const buildings = makeBuildings(data)
  const outlines = stripes(data.buildings.map(rings => rings[0]), .42, '#9d998b', .3, .72)
  const contacts = stripes(data.buildings.map(rings => rings[0]), 1.5, '#302c27', .045, .53)
  scene.add(contacts, buildings, outlines)
  const street = new Group()
  for (const [tier, width, border, ash] of [
    [0, 1.1, '#aaa196', '#55565b'], [1, 2.7, '#aaa092', '#51555c'],
    [2, 6, '#b5a796', '#414750'],
  ] as const) {
    const lines = data.roads.filter(road => road[0] === tier).map(road => road[1])
    street.add(stripes(lines, width + (tier === 2 ? 1.85 : .72), border, .12 + tier * .018))
    street.add(stripes(lines, width, ash, .17 + tier * .018))
    if (tier === 2) street.add(stripes(lines, .15, '#c3b8a4', .235, .66))
  }
  scene.add(street)
  const streetWarm = street.children.map(child => (child as Mesh<PlaneGeometry,MeshBasicMaterial>).material.color.clone())
  const streetNight = ['#292f38', '#273341', '#293740', '#354754', '#596b76', '#3b4d59', '#66747c'].map(color => new Color(color))
  const streetAtlas = ['#cec3ab', '#fbf4e6', '#bcaf95', '#f5ecdb', '#a99678', '#fdf8e8', '#d3c2a3'].map(color => new Color(color))
  const graph = new Group()
  const web = stripes(data.roads.filter(([tier]) => tier >= 1).map(row => row[1]), 1.02, '#a4d8e3', .15, .65)
  const junctions = pins(data.nodes, '#b7ecf4', 2.4)
  graph.add(web, junctions.mesh)
  scene.add(graph)

  const land = landCover(data)
  scene.add(land.layer)

  const placeGroups = [
    pins(data.venues.filter(p => p[1] === 0).map(p => p[0]), '#79af9d', 2.55),
    pins(data.venues.filter(p => p[1] === 1).map(p => p[0]), '#68b3cf', 3.25),
    pins(data.venues.filter(p => p[1] >= 2).map(p => p[0]), '#ffc492', 4.05),
  ]
  scene.add(...placeGroups.map(group => group.mesh))
  const mainRoad = stripes(data.routes.flatMap(route => route.arterial), 7.1, '#e1bd80', .30, .001)
  street.add(mainRoad)

  const start = new Group(), end = new Group()
  const endpoints = [start, end].map((group, i) => {
    const coordinates = data.routes[0].coordinates
    const [px, pz] = coordinates[i ? coordinates.length - 1 : 0]
    group.position.set(px, .88, pz)
    const ring = new Mesh(new RingGeometry(5.7, 9.4, i ? 4 : 28), basic(i ? '#ffb7dc' : '#c5f3fc'))
    ring.rotation.x = -Math.PI / 2
    const center = new Mesh(new CircleGeometry(3.7, 18), basic('#f4fafd'))
    center.rotation.x = -Math.PI / 2
    group.add(ring, center)
    return group
  })
  const waves = [
    makeRoute(data.routes[0].coordinates, BLUE, 6.2, .57),
    makeRoute(data.routes[1].coordinates, ROSE, 3.8, .71),
  ]
  const routeGroup = new Group()
  const casing = [
    makeRoute(data.routes[0].coordinates, '#f8f3e1', 7.4, .49),
    makeRoute(data.routes[1].coordinates, '#f8f3e1', 4.65, .66),
  ]
  routeGroup.add(...casing.map(wave => wave.mesh), ...waves.map(wave => wave.mesh), ...endpoints)
  scene.add(routeGroup)

  const streetLine = focusPath(data)
  const streetStart = along(streetLine, 5)
  const details = makeStudioDetails(data, streetStart)
  scene.add(details.floor, details.group)
  const viewDirection = along(streetLine, 68).sub(streetStart).normalize()
  if (!viewDirection.lengthSq()) viewDirection.set(0, 0, -1)
  const low = streetStart.clone().setY(6.9)
  const lowTarget = streetStart.clone().addScaledVector(viewDirection, 42).setY(3.8)
  const trace = data.routes[0].coordinates.concat(data.routes[1].coordinates)
  const routeRadius = Math.max(...trace.map(([px, pz]) => Math.hypot(px, pz)))
  const target = new Vector3()
  const mobile = matchMedia('(max-width: 720px)')
  const heroTarget = streetStart.clone().addScaledVector(viewDirection, 56).setY(8)
  const aerial = heroTarget.clone().add(new Vector3(-158, 215, 272))
  const planes = new Vector3(945, 1340, 2730)
  const overhead = new Vector3(0, Math.max(1320, routeRadius * 2.24), .16)
  const separated = along(data.routes[1].coordinates, 230).multiplyScalar(.13)
  const waypoints = [
    [0, aerial, heroTarget],
    [.15, low.clone().addScaledVector(viewDirection, -100).setY(142), lowTarget.clone()],
    [.225, low, lowTarget],
    [.295, low.clone().addScaledVector(viewDirection, 28).setY(20), lowTarget.clone().addScaledVector(viewDirection, 15)],
    [.442, overhead, new Vector3()],
    [.615, overhead.clone().add(separated).multiplyScalar(1.02), separated],
    [.72, planes, new Vector3(0, 273, -30)],
    [.79, planes.clone().add(new Vector3(35, 32, -32)), new Vector3(0, 273, -30)],
    [.88, overhead, new Vector3()],
    [1, overhead.clone().multiplyScalar(1.15), new Vector3()],
  ] as const
  let width = 0, height = 0
  let budget = 4

  function draw(time: number) {
    const nextWidth = canvas.clientWidth, nextHeight = canvas.clientHeight
    if (!nextWidth || !nextHeight) return
    if (width !== nextWidth || height !== nextHeight) {
      width = nextWidth
      height = nextHeight
      renderer.setSize(width, height, false)

    }
    const i = waypoints.findIndex(([at]) => at >= time)
    const after = waypoints[Math.max(1, i < 0 ? waypoints.length-1 : i)]
    const before = waypoints[Math.max(0, waypoints.indexOf(after)-1)]
    const progress = span(time, before[0], after[0])
    camera.position.copy(before[1]).lerp(after[1], progress)
    target.copy(before[2]).lerp(after[2], progress)
    const flatten = span(time, .295, .45)
    const expand = span(time, .64, .725) * (1 - span(time, .79, .885))
    const darkMap = span(time, .855, .957)
    const focusDim = span(time, .78, .802) * (1 - span(time, .884, .93))
    const exploded = expand > .006
    const mapFraming = span(time, .33, .455) * (1 - span(time, .64, .70))
    const availability = Math.max(mapFraming, expand * .62, darkMap * .83)
    const reveal = 1 - span(time, .76, .86)
    const narrow = mobile.matches
    camera.fov = narrow ? mix(53, 66, Math.max(mapFraming, expand, darkMap)) : mix(43, 51, expand)
    if (narrow) camera.position.y += Math.max(mapFraming * 1.52, darkMap * .94, expand * .66) * routeRadius
    if (narrow && expand > 0) camera.position.lerp(target, -.42 * expand)
    camera.near = Math.max(.7, camera.position.y / 32)
    camera.setViewOffset(width, height, -width * availability * (narrow ? .045 * mapFraming : .107), -height * availability * (narrow ? -.025 * mapFraming + .10 * expand : 0), width, height)
    camera.lookAt(target)
    const atmosphere = scene.background as Color
    atmosphere.copy(cobalt).lerp(mist, span(time, .08, .22) * (1 - flatten)).lerp(map, flatten)
      .lerp(cobalt, Math.max(darkMap, expand, focusDim * .93))
    ;(scene.fog as FogExp2).color.copy(atmosphere)
    ;(scene.fog as FogExp2).density = mix(.00071, .00016, flatten)
    ground.material.color.set('#71685a').lerp(map, flatten).lerp(cobalt, Math.max(darkMap, focusDim * .86))
    ground.visible = !exploded || expand < .40
    base.visible = flatten < .995
    details.floor.visible = flatten < .995
    contacts.visible = flatten < .70
    contacts.material.opacity = .49 * (1 - flatten)
    outlines.visible = flatten > .38
    outlines.position.y = expand * altitudes[1] + .40
    outlines.material.opacity = flatten * .52
    for (let index = 0; index < street.children.length - 1; index++) {
      const band = street.children[index] as Mesh<PlaneGeometry,MeshBasicMaterial>
      band.material.color.copy(streetWarm[index]).lerp(streetAtlas[index], flatten).lerp(streetNight[index], darkMap)
    }
    buildings.material.uniforms.fogTint.value.copy(atmosphere)
    buildings.material.uniforms.density.value = mix(.00062, .0001, flatten)
    buildings.material.uniforms.flatten.value = flatten
    buildings.material.uniforms.nightMap.value = Math.max(darkMap, focusDim)
    buildings.position.y = expand * altitudes[1]
    street.position.y = expand * altitudes[2]
    details.group.visible = flatten < .77
    details.scatter.uniforms.amount.value = 1 - flatten
    graph.visible = exploded
    graph.position.y = expand * altitudes[4]
    graph.children[1].position.y = .45
    web.material.opacity = expand * .93
    junctions.material.opacity = expand * .88
    land.layer.visible = exploded
    land.material.opacity = expand * .94
    routeGroup.position.y = street.position.y
    mainRoad.visible = time > .485
    mainRoad.material.opacity = span(time, .485, .56) * reveal * (.36 + expand * .27)
    const fastestDraw = span(time, .452, .518)
    const alternativeDraw = span(time, .535, .633)
    waves[0].update(fastestDraw)
    waves[1].update(alternativeDraw)
    casing[0].update(fastestDraw)
    casing[1].update(alternativeDraw)
    endpoints[0].visible = time > .439 && (reveal > .08 || darkMap > .48)
    endpoints[0].scale.setScalar(.5 + span(time, .44, .468) * .5)
    endpoints[1].visible = time > .439 && (reveal > .08 || darkMap > .48)
    endpoints[1].scale.setScalar(.6 + span(time, .44, .468) * .4)
    placeGroups.forEach(({ mesh, material }, index) => {
      mesh.visible = time > .53 && (reveal > .01 || exploded)
      mesh.position.y = .93 + expand * altitudes[3]
      material.opacity = span(time, .52 + index * .014, .605 + index * .014) * reveal *
        (index === 0 ? .12 + expand * .89 : .91) + expand * .62
    })
    guides.forEach((guide, i) => {
      guide.visible = exploded
      guide.position.y = .42 + expand * altitudes[i]
      guide.material.opacity = expand * .85
      slabs[i].visible = exploded && i !== 0
      slabs[i].position.y = -.45 + expand * altitudes[i]
      slabs[i].material.opacity = expand * .86
    })
    const frameStart = performance.now()
    renderer.render(scene, camera)
    const elapsed = performance.now() - frameStart
    canvas.dataset.renderMs = elapsed.toFixed(2)
    if (!software && elapsed > 40 && --budget === 0) {
      const ratio = Math.min(renderer.getPixelRatio(), .82)
      renderer.setPixelRatio(ratio)
      renderer.render(scene, camera)
    }
  }

  function dispose() {
    scene.traverse(node => {
      if (node instanceof Mesh) {
        node.geometry.dispose()
        node.material.dispose()
        if (node instanceof InstancedMesh) node.dispose()
      }
    })
    land.texture.dispose()
    renderer.dispose()
  }
  function screen(point: Point, lift: number) {
    const projected = new Vector3(point[0], lift, point[1]).project(camera)
    const x = (projected.x + 1) * width / 2
    const y = (1 - projected.y) * height / 2
    return { x, y, visible: x > 16 && x < width - 40 && y > 62 && y < height - 45 }
  }

  return {
    draw, dispose,
    project: (point: Point, lift = 0) => screen(point, lift + routeGroup.position.y),
    layerAnchor: (index: number) => screen([plateBounds[2] - 125, plateBounds[1] + 395], guides[4-index].position.y),
  }
}
