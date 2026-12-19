import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'

gsap.registerPlugin(ScrollTrigger)

const disclosures = [
  [0, 'Illustrative nighttime environment. Lighting is unverified.'],
  [12, 'Illustrative street artwork. Lighting is unverified.'],
  [30, 'F037, western Vesu. Actual mapped geography.'],
  [50, 'Mapped establishments may be closed or inaccessible.'],
  [66, 'Dynamic World land cover at 10 m. Environmental context only.'],
  [80, 'Three separate objectives. No personal safety score.'],
  [98, 'Frozen Stage F evaluation. Routing correctness and mapped preferences.'],
  [112, 'F037 evaluation preview. Verified illumination is unavailable.'],
] as const

/** The source prototype uses a 120-unit timeline and 1.2-second native scroll scrub. */
export function mountFilm(root: HTMLElement) {
  const context = gsap.context(() => {}, root)
  const initialize = () => {
    const $ = (selector: string) => root.querySelector<HTMLElement>(selector)!
    const q = (selector: string) => Array.from(root.querySelectorAll(selector))
    const layers = q('#mi > svg, #mi > #bw')
    const footprints = q('#bw svg')
    const baseline = q('.rt[data-route="0"]')
    const alternate = q('.rt[data-route="1"]')
    const places = q('.poi')
    const visualObjectives = q('.pd')
    const portrait = matchMedia('(max-width: 760px)').matches
    gsap.set('#p1', { opacity: 1 })
    gsap.set('#p3', { transformOrigin: '0% 50%' })
    gsap.set('#p4', { transformOrigin: '100% 50%' })
    gsap.set('#mi', { rotationX: 66, rotationZ: -24, scale: .7, y: '8vh' })
    // SVG pathLength normalizes the arc length to one. Animate its attribute without CSS pixel rounding.
    gsap.set('.rt,.pr', { attr: { 'stroke-dasharray': 1, 'stroke-dashoffset': 1 } })
    gsap.set(places, { opacity: 0, transformOrigin: 'center', scale: 0 })
    gsap.set(layers[0], { z: 0 })
    gsap.set(layers[2], { z: 2 })
    footprints.forEach((sheet, i) => gsap.set(sheet, { z: 3 + i * 5 }))
    gsap.set(layers[3], { opacity: 0, z: 18 })
    gsap.set(layers[4], { opacity: 0, z: 30 })
    gsap.set('.pd,.pl,.layer-sheet', { opacity: 0 })
    gsap.set('#phone', { y: 70, autoAlpha: 0 })
    gsap.set('#hb', { autoAlpha: 0 })
    gsap.set('.t', { autoAlpha: 0 })
    gsap.set('#stats,#pareto', { autoAlpha: 0 })

    const timeline = gsap.timeline({
      defaults: { ease: 'none' },
      scrollTrigger: { trigger: root, start: 'top top', end: 'bottom bottom', scrub: 1.2 },
    })
    const tx = (selector: string, show: number, hide: number) => timeline
      .fromTo(selector, { autoAlpha: 0, y: 30, filter: 'blur(8px)' },
        { autoAlpha: 1, y: 0, filter: 'blur(0px)', duration: 3 }, show)
      .to(selector, { autoAlpha: 0, y: -24, filter: 'blur(8px)', duration: 2.5 }, hide)

    timeline.to('#hero', { autoAlpha: 0, scale: 1.4, filter: 'blur(10px)', duration: 7 }, 3)
      .to('#p1', { scale: 1.5, duration: 18 }, 0)
      .to('#p1', { opacity: 0, duration: 5 }, 12)
      .fromTo('#p2', { scale: 1, opacity: 0 }, { opacity: 1, duration: 5 }, 12)
      .to('#p2', { scale: 1.9, duration: 22 }, 12)
      .fromTo('#p3', { opacity: 0, scale: .9, x: '-6vw' }, { opacity: 1, duration: 3 }, 14)
      .to('#p3', { scale: 2.8, x: '-14vw', duration: 13 }, 14)
      .to('#p3', { opacity: 0, duration: 3 }, 25)
      .fromTo('#p4', { opacity: 0, scale: .9, x: '6vw' }, { opacity: 1, duration: 3 }, 15)
      .to('#p4', { scale: 2.8, x: '14vw', duration: 13 }, 15)
      .to('#p4', { opacity: 0, duration: 3 }, 26)
      .to('#hb', { autoAlpha: 1, duration: 1 }, 9)
    tx('#t1', 14, 26)
    timeline.to('#ts', { opacity: 1, duration: 4 }, 28)
      .to('#p2', { filter: 'blur(5px) saturate(.5) sepia(.4)', duration: 6 }, 29)
      .to('#paper', { opacity: 1, duration: 5 }, 32)
      .to('#mapwrap', { opacity: 1, duration: 4 }, 31)
      .to('#mi', { rotationX: 0, rotationZ: 0, scale: 1, y: 0, duration: 9 }, 31)
      .to('#ts', { opacity: 0, duration: 3 }, 38)
    tx('#t2', 37, 49)
    if (!portrait) timeline.to('#mi', { x: '8vw', scale: .89, duration: 5 }, 37)
    timeline.to(baseline, { attr: { 'stroke-dashoffset': 0 }, duration: 11 }, 38)
      .to(alternate, { attr: { 'stroke-dashoffset': 0 }, duration: 11 }, 50)
    tx('#t3', 52, 66)
    if (!portrait) timeline.to('#mi', { x: '-9vw', scale: .89, duration: 5 }, 50)
    timeline.to(layers[3], { opacity: 1, duration: 2 }, 54)
      .to(places, { opacity: 1, scale: 1, stagger: .08, duration: 2 }, 54)

    // Use the reference layer order. Portrait spacing keeps all five sheets inside the frame.
    const lift = portrait ? .39 : .72
    timeline.to('#mi', { rotationX: 58, rotationZ: -28, scale: portrait ? .60 : .64, x: portrait ? 0 : '-7vw', y: portrait ? '4vh' : '10vh', duration: 8 }, 67)
      .to(layers[2], { z: 90 * lift, duration: 8 }, 67)
      .to(layers[1], { z: 190 * lift, duration: 8 }, 67)
      .to(footprints, { z: (i: number) => i * 30 * lift, duration: 8 }, 67)
      .to(layers[3], { z: 330 * lift, duration: 8 }, 67)
      .to(layers[4], { opacity: 1, z: 460 * lift, duration: 8 }, 67)
      .to('.layer-sheet', { opacity: .65, duration: 5 }, 68)
    tx('#t4', 69, 79)
    timeline.to('#mi', { rotationX: 0, rotationZ: 0, scale: 1, x: 0, y: 0, duration: 5 }, 80)
      .to([layers[1], layers[2], layers[3], layers[4]], { z: 0, duration: 5 }, 80)
      .to(layers[4], { opacity: 0, duration: 3 }, 80)
      .to('.layer-sheet', { opacity: 0, duration: 4 }, 80)
      .to(footprints, { z: (i: number) => 3 + i * 5, duration: 5 }, 80)
      .to('#mapwrap', { opacity: 0, scale: 1.15, duration: 4 }, 84)
      .to('#paper', { opacity: 0, duration: 4 }, 84)
      .to('#ink', { opacity: 1, duration: 4 }, 84)
      .to('#pareto', { autoAlpha: 1, duration: 3 }, 85)
      .to(visualObjectives, { opacity: 1, stagger: .7, duration: 1 }, 86)
      .to('.pl', { opacity: 1, duration: 2 }, 96)
    tx('#t5', 87, 98)
    timeline.to('#pareto', { autoAlpha: 0, duration: 3 }, 98)
      .to('#ink', { opacity: 0, duration: 5 }, 97)
      .to('#blue', { opacity: 1, duration: 5 }, 97)
      .to('#stats', { autoAlpha: 1, duration: 3 }, 100)
    tx('#t6', 101, 111)
    root.querySelectorAll<HTMLElement>('[data-n]').forEach(element => {
      const counter = { value: 0 }
      const target = Number(element.dataset.n)
      timeline.to(counter, { value: target, duration: 7, onUpdate: () => {
        element.textContent = Math.round(counter.value).toLocaleString('en-US')
      } }, 101)
    })
    timeline.to('#stats,#blue', { autoAlpha: 0, duration: 3 }, 111)
      .to('#cta', { opacity: 1, duration: 4 }, 111)
      .to('#phone', { autoAlpha: 1, y: 0, duration: 4 }, 112)
      .to('.pr[data-route="0"]', { attr: { 'stroke-dashoffset': 0 }, duration: 5 }, 114)
      .to('.pr[data-route="1"]', { attr: { 'stroke-dashoffset': 0 }, duration: 5 }, 116)
      .fromTo('#t7', { autoAlpha: 0, y: 30 }, { autoAlpha: 1, y: 0, duration: 4 }, 114)
      .to('#hb', { autoAlpha: 0, duration: 1 }, 116)

    let lastDisclosure = -1
    timeline.eventCallback('onUpdate', () => {
      const unit = timeline.time()
      const index = disclosures.reduce((last, disclosure, i) => unit >= disclosure[0] ? i : last, 0)
      if (index !== lastDisclosure) {
        $('#cap').textContent = disclosures[index][1]
        lastDisclosure = index
      }
      $('#pb i').style.transform = 'scaleY(' + timeline.progress() + ')'
      root.dataset.unit = unit.toFixed(2)
    })
    root.dataset.ready = 'true'
    root.dataset.unit = '0'
    ScrollTrigger.refresh()
  }
  try {
    context.add(initialize)
  } catch (error) {
    context.revert()
    delete root.dataset.ready
    delete root.dataset.unit
    throw error
  }
  return () => {
    context.revert()
    delete root.dataset.ready
    delete root.dataset.unit
  }
}
