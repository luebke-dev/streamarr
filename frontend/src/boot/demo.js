// Included only in the public static build. Never contact an actual server or
// start the device, WebSocket, payment or error-reporting boot modules.
import { defineBoot } from '#q-app/wrappers'
import axios from 'axios'
import { api } from './axios'
import { demoAdapter, films } from '../services/demoLibrary'

export default defineBoot(async ({ router }) => {
  api.defaults.adapter = axios.defaults.adapter = demoAdapter
  const durations = await fetch('/demo/media/durations.json').then((r) => r.json())
  for (const film of films) {
    film.duration = durations[film.guid]
    film.runtime = Math.round(film.duration / 60)
  }
  router.beforeEach((to) => {
    if (['/', '/search', '/movies'].includes(to.path)) return true
    if (films.some(({ guid }) => to.path === '/media/' + guid || to.path === '/play/' + guid))
      return true
    return '/'
  })
  // Favorites and viewing progress are local to this tab. Reloading resets
  // the guest immediately, and idle tabs also return to a fresh session.
  let timer
  function resetTimer() {
    clearTimeout(timer)
    timer = setTimeout(
      () => {
        if (document.querySelector('video:not([ended])')?.paused === false) resetTimer()
        else window.location.replace('/demo/?reset=' + Date.now())
      },
      30 * 60 * 1000,
    )
  }
  for (const event of ['pointerdown', 'keydown']) window.addEventListener(event, resetTimer)
  resetTimer()
})
