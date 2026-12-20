import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import MediaReview from 'src/components/MediaReview.vue'

const request = vi.hoisted(() => vi.fn(async () => ({ data: { status: 'pending' } })))
vi.mock('boot/axios', () => ({ api: { request } }))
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
vi.mock('src/components/ReportProblemDialog.vue', () => ({ default: { template: '<span />' } }))

function review(requestable) {
  const box = { template: '<div><slot /></div>' }
  return mount(MediaReview, {
    props: {
      item: { guid: 'series', media_type: 'SHOWS', title: 'Show' },
      target: 'episode',
      requestable,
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
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
        QBtn: { props: ['label'], template: '<button>{{label}}</button>' },
      },
    },
  })
}
it('hides the request action during instant playback', () => {
  expect(review(false).find('button').exists()).toBe(false)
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
    data: { quality: 'auto', text: '' },
  })
  expect(view.find('button').attributes('to')).toBe('/acquisition')
})
