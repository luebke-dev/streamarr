import { shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createI18n } from 'vue-i18n'
import { QBtn } from 'quasar'
import { nextTick, ref } from 'vue'
import { expect, it, vi } from 'vitest'
import AudioPlayer from 'src/features/music/AudioPlayer.vue'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'

vi.mock('vue-router', () => ({ useRouter: () => ({}) }))
vi.mock('src/shared/api/client', () => ({ api: {} }))
vi.mock('src/features/library/useFavorite', () => ({
  useFavorite: () => ({ isFavorited: ref(false), checkStatus: vi.fn() }),
}))
vi.mock('src/features/playback/useMediaSession', () => ({ useAudioSession: vi.fn() }))
vi.mock('src/features/library/artwork/usePosterSource', () => ({ usePosterSource: () => ref('') }))

it.each([
  ['de', 'Download pausiert'],
  ['en', 'Download paused'],
])(
  'shows the reason before a long song name and allows explicit retry (%s)',
  async (locale, text) => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const player = useAudioPlayerStore()
    const retry = vi.spyOn(player, 'retry').mockImplementation(() => {})
    player.isVisible = true
    player.requestedTrack = {
      guid: 'song',
      title: 'A song title with a long list of collaborators',
    }
    player.error = 'paused'
    const view = shallowMount(AudioPlayer, {
      global: {
        plugins: [pinia, createI18n({ legacy: false, locale, messages: { de, en } })],
        components: { QBtn },
      },
    })
    const status = () => view.get('.audio-notice[role="status"]')
    expect(status().text()).toBe(text + ' · ' + player.requestedTrack.title)
    expect(retry).not.toHaveBeenCalled()
    await status().getComponent(QBtn).trigger('click')
    expect(retry).toHaveBeenCalledTimes(1)
    player.error = null
    player.statusMessage = 'transferring'
    player.downloadProgress = 37.6
    await nextTick()
    expect(status().text()).toMatch(/^38% · /)
    player.statusMessage = null
    await nextTick()
    expect(view.find('.audio-notice').exists()).toBe(false)
    view.unmount()
  },
)
