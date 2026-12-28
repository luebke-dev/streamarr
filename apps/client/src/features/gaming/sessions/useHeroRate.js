import { onBeforeUnmount, onMounted, ref } from 'vue'
import { androidGameNetwork, listenGameNetwork } from 'src/platform/android/game'
import { desktopNetwork } from 'src/platform/desktop/game'
import { isAndroidApp, isDesktopApp } from 'src/platform/runtime'
import { heroRate, readPreferences } from './gamePreferences'

// Preview policy is device-wide and independent of per-game encoder settings.
export function useHeroRate(hero) {
  const fps = ref(6)
  if (!hero) return fps
  const preference = readPreferences().heroFps
  const connection = navigator.connection
  let revision = 0
  let unlisten
  function select(type) {
    fps.value = heroRate(preference, type || connection?.type, connection?.effectiveType)
  }
  select(isAndroidApp() && !connection?.type ? 'cellular' : connection?.type)

  async function refresh() {
    const current = ++revision
    let network
    if (isAndroidApp()) network = (await androidGameNetwork()).network
    else if (isDesktopApp()) network = await desktopNetwork()
    if (current === revision) select(network)
  }

  onMounted(() => {
    if (preference) return
    connection?.addEventListener?.('change', refresh)
    if (isAndroidApp()) unlisten = listenGameNetwork(refresh)
    refresh()
  })
  onBeforeUnmount(() => {
    revision++
    connection?.removeEventListener?.('change', refresh)
    unlisten?.()
  })
  return fps
}
