import '@fontsource-variable/inter'
import '@fontsource-variable/plus-jakarta-sans'
import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
const { pathname, search, hash } = window.location
const legacyMap = pathname === '/' && new URLSearchParams(search).has('area')
if (legacyMap) window.history.replaceState(null, '', '/map' + search + hash)
const viewingMap = legacyMap || pathname === '/map' || pathname === '/map/'
const Screen = viewingMap
  ? lazy(() => import('./App').then(({ App }) => ({ default: App })))
  : lazy(() => import('./CinematicHome').then(({ CinematicHome }) => ({ default: CinematicHome })))
document.title = viewingMap ? 'SafetyNavigation · Plan your walk' : 'SafetyNavigation · A city after dark'

createRoot(document.getElementById('root')!).render(<StrictMode><Suspense><Screen /></Suspense></StrictMode>)
