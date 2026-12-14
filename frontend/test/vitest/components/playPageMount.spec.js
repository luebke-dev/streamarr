import { shallowMount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createI18n } from 'vue-i18n'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import PlayPage from 'src/pages/PlayPage.vue'

const checkContent = vi.hoisted(() => vi.fn())
vi.mock('src/composables/usePlaybackBootstrap', () => ({
  usePlaybackBootstrap: () => ({ checkContent }),
}))

afterEach(() => vi.unstubAllGlobals())

async function mountEpisode() {
  checkContent.mockClear()
  vi.stubGlobal('WebSocket', { OPEN: 1 })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/play/:id', component: PlayPage }],
  })
  await router.push('/play/test?type=episode')
  const view = shallowMount(PlayPage, {
    global: {
      plugins: [createPinia(), router, createI18n({ legacy: false, missingWarn: false })],
    },
  })
  return { view, router }
}

it('initializes the page including native skip watchers before playback', async () => {
  const { view } = await mountEpisode()
  expect(checkContent).toHaveBeenCalledOnce()
  view.unmount()
})

it.each([false, true])('handles native episode completion with cancellation %s', async (cancel) => {
  const { view, router } = await mountEpisode()
  const page = view.vm
  page.status = 'native-streaming'
  page.loading = false
  page.hasNextEpisode = true
  page.nextEpisodeData = { guid: 'next', title: 'Second episode' }
  page.cancelAdvance = cancel
  page.nativePlayer.state.value = { itemGuid: 'test', ended: true, position: 100 }
  await flushPromises()
  expect(router.currentRoute.value.path).toBe(cancel ? '/play/test' : '/play/next')
  view.unmount()
})
