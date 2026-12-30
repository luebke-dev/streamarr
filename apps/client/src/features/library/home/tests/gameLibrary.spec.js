import { createPinia } from 'pinia'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import LatestItemsSection from 'src/features/library/sections/LatestItemsSection.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/shared/api/cachedRequests', () => ({ cachedApiGet: vi.fn() }))

describe('game library', () => {
  it('uses only the regular poster caption and restricts play to available games', async () => {
    const game = {
      title: 'Test',
      guid: 'game',
      media_type: 'GAMES',
      availability_status: 'available',
    }
    const other = { ...game, guid: 'other', title: 'Other', availability_status: 'unknown' }
    const offer = {
      ...game,
      guid: 'offer',
      title: 'Offer',
      availability_status: 'downloadable',
      release_date: '2021-08-03',
    }
    const wrapper = mount(LatestItemsSection, {
      props: { section: { rendered_items: [game, other, offer] }, mediaType: 'GAMES' },
      global: {
        plugins: [createPinia()],
        mocks: { $t: (key) => key },
        stubs: {
          'q-btn': { template: '<button />' },
          'q-icon': true,
          'q-card': { template: '<div><slot /></div>' },
        },
      },
    })
    await nextTick()
    expect(wrapper.findAll('.artwork-fallback')).toHaveLength(3)
    expect(wrapper.text()).not.toContain('viewingHistory.gameUnknown')
    expect(wrapper.text()).not.toContain('viewingHistory.gameDownload')
    expect(wrapper.text()).toContain('2021')
    await wrapper.get('[data-couch-item="offer"]').trigger('tv-play')
    await wrapper.get('[data-couch-item="other"]').trigger('tv-play')
    expect(wrapper.emitted('play-item')).toBeUndefined()
    await wrapper.get('[data-couch-item="game"]').trigger('tv-play')
    expect(wrapper.emitted('play-item')).toEqual([[game]])
    expect(wrapper.find('button.full-width').exists()).toBe(false)
    await wrapper.get('[data-couch-item="game"]').trigger('click')
    expect(wrapper.emitted('navigate-to-item')).toEqual([[game]])
    wrapper.unmount()
  })
})

describe('games carousel', () => {
  it('uses the media id of a local search hit for both play and details', async () => {
    const Hero = (await import('src/features/library/sections/HeroCarouselSection.vue')).default
    const hit = {
      id: 'local-game',
      in_library: true,
      availability_status: 'available',
      title: 'Test',
      type: 'games',
      backdrop_path: 'https://example.org/game.jpg',
    }
    const wrapper = mount(Hero, {
      props: { section: { rendered_items: [hit] }, mediaType: 'GAMES' },
      global: {
        plugins: [createPinia()],
        mocks: { $t: (key) => key },
        stubs: {
          HeroCarousel: {
            name: 'HeroCarousel',
            props: ['items', 'primaryButtonLabelFn'],
            template: '<div />',
          },
        },
      },
    })
    await nextTick()
    const carousel = wrapper.getComponent({ name: 'HeroCarousel' })
    const [item] = carousel.props('items')
    expect(item.guid).toBe(hit.id)
    expect(carousel.props('primaryButtonLabelFn')(item)).toBe('common.playGame')
    carousel.vm.$emit('primaryAction', item)
    carousel.vm.$emit('details', item)
    expect(wrapper.emitted('play-item')[0][0].guid).toBe(hit.id)
    expect(wrapper.emitted('navigate-to-item')[0][0].guid).toBe(hit.id)
    wrapper.unmount()
  })
})
