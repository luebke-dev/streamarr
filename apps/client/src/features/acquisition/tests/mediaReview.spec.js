import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import MediaReview from 'src/features/acquisition/MediaReview.vue'

const request = vi.hoisted(() => vi.fn(async () => ({ data: { status: 'pending' } })))
vi.mock('src/shared/api/client', () => ({ api: { request } }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))
vi.mock('vue-i18n', async (original) => {
  const { createI18n } = await original()
  const de = (await import('src/i18n/de-DE')).default
  const i18n = createI18n({ legacy: false, locale: 'de', messages: { de } })
  return { useI18n: () => i18n.global }
})
vi.mock('src/features/acquisition/ReportProblemDialog.vue', () => ({
  default: { template: '<span />' },
}))

function review(requestable, props = {}) {
  const box = { template: '<div><slot /></div>' }
  return mount(MediaReview, {
    props: {
      item: { guid: 'series', media_type: 'SHOWS', title: 'Show' },
      target: 'episode',
      requestable,
      ...props,
    },
    global: {
      mocks: { $t: (key) => key },
      directives: { closePopup: () => {} },
      stubs: {
        QCard: box,
        QCardSection: box,
        QSelect: true,
        QInput: true,
        QExpansionItem: true,
        QItem: true,
        QItemSection: true,
        QItemLabel: true,
        QChip: true,
        QTooltip: true,
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
        QBtn: { props: ['label'], template: '<button>{{label}}</button>' },
      },
    },
  })
}
it('hides the request action during instant playback', () => {
  expect(review(false).find('button').exists()).toBe(false)
})
it('keeps report and admin actions as accessible buttons in the shared action row', async () => {
  const props = { item: { guid: 'movie', media_type: 'MOVIES', title: 'Movie' }, target: 'movie' }
  const view = review(false, props)
  expect(view.findAll('button')).toHaveLength(1)
  expect(view.get('[aria-label="player.reportProblem"]').attributes('outline')).toBeDefined()
  await view.setProps({ admin: true })
  expect(view.findAll('button')).toHaveLength(2)
  const manage = view.get('[aria-label="Beschaffung"]')
  expect(manage.element.parentElement).toBe(view.get('button').element.parentElement)
  expect(manage.attributes('outline')).toBeDefined()
  await manage.trigger('click')
  await flushPromises()
  expect(request).toHaveBeenCalledWith(
    expect.objectContaining({ url: '/api/acquisition/item/movie' }),
  )
})
it('submits the selected episode and links to the inbox', async () => {
  const view = review(true)
  await view.find('button').trigger('click')
  await view
    .findAll('button')
    .find((b) => b.text() === 'Anfrage senden')
    .trigger('click')
  await flushPromises()
  expect(request).toHaveBeenCalledWith({
    url: '/api/acquisition/item/episode/requests',
    method: 'post',
    data: { text: '' },
  })
  expect(view.find('button').attributes('to')).toBe('/requests')
})
