import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createI18n } from 'vue-i18n'
import { QCard, QIcon } from 'quasar'
import MediaCastRow from 'src/features/library/details/MediaCastRow.vue'

vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('src/shared/api/client', () => ({ api: {} }))
enableAutoUnmount(afterEach)

async function render(castMembers) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: {} },
      { name: 'person', path: '/person/:guid', component: {} },
    ],
  })
  await router.push('/')
  const i18n = createI18n({
    legacy: false,
    locale: 'de',
    messages: { de: { common: { cast: 'Besetzung' } } },
  })
  const wrapper = mount(MediaCastRow, {
    props: { castMembers },
    global: {
      plugins: [router, i18n],
      components: { QCard, QIcon },
      stubs: { ArtworkImage: { template: '<div><slot /></div>' } },
    },
  })
  return { wrapper, router }
}

it('keeps names and roles below portraits in one navigable link per credit', async () => {
  const { wrapper, router } = await render([
    {
      guid: 'credit-1',
      character: 'Dr. Hale',
      job: 'Acting',
      person: { guid: 'actor', name: 'Jo Evans', profile_path: '/portrait.jpg' },
    },
    { guid: 'credit-2', job: 'Director', person: { guid: 'director', name: 'A. Long Name' } },
  ])
  const cards = wrapper.findAll('.media-scrollable-row .cast-card')
  expect(cards).toHaveLength(2)
  expect(cards[0].attributes('href')).toBe('/person/actor')
  expect(cards[0].attributes('data-couch-item')).toBe('cast-credit-1')
  expect(cards[0].get('.poster-card + .poster-caption strong').text()).toBe('Jo Evans')
  expect(cards[0].get('.poster-caption .ellipsis').text()).toBe('Dr. Hale')
  expect(cards[1].get('.poster-caption .ellipsis').text()).toBe('Director')
  expect(cards[1].find('.artwork-fallback .mdi-account').exists()).toBe(true)
  expect(
    wrapper
      .find('.poster-overlay, .poster-card[aria-keyshortcuts], .poster-card[tabindex]')
      .exists(),
  ).toBe(false)
  await cards[0].get('.poster-caption').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/person/actor')
  await cards[1].trigger('keydown', { key: ' ' })
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/person/director')
})

it('hides an empty row when credits have no linked person', async () => {
  const { wrapper } = await render([null, { person: null }, { person: { name: 'Anonymous' } }])
  expect(wrapper.find('.cast-section').exists()).toBe(false)
})
