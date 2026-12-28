import { afterEach, expect, it, vi } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { QSelect } from 'quasar'
import de from 'src/i18n/de-DE'
import AcquisitionPage from 'src/features/acquisition/AcquisitionPage.vue'
import AcquisitionPolicy from 'src/features/admin/configuration/AcquisitionPolicy.vue'

const request = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api: { request } }))
vi.mock('quasar', async (real) => ({
  ...(await real()),
  useQuasar: () => ({ notify: vi.fn() }),
}))

let page
function show(component, props) {
  page = mount(component, {
    props,
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        RouterLink: RouterLinkStub,
        PageEndTrigger: true,
      },
    },
  })
  return flushPromises()
}

afterEach(() => {
  page?.unmount()
  request.mockReset()
})

it.each([
  ['requests', false, 'approve'],
  ['issues', false, 'resolve'],
  ['requests', true, 'cancel'],
  ['issues', true, 'cancel'],
])('only queries %s and submits its own actions (personal %s)', async (view, personal, action) => {
  const entry = {
    guid: 'abc',
    status: 'pending',
    media_item_guid: 'item',
    thread: [{ at: '2026-01-15T12:00:00Z', status: 'pending', text: 'Example', author: null }],
    ...(view === 'issues' && { reason: 'bad_audio', automation_state: 'manual' }),
  }
  request.mockImplementation(async ({ url }) => ({
    data: url.endsWith('/access') ? [] : [{ title: 'City', user: 'Alex', entry }],
  }))
  await show(AcquisitionPage, { view, personal })
  const url = '/api/acquisition/' + view
  expect(request).toHaveBeenCalledTimes(view === 'requests' ? 2 : 1)
  if (view === 'requests')
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: '/api/acquisition/access',
        method: 'get',
        params: { mine: personal, offset: 0 },
      }),
    )
  expect(request).toHaveBeenCalledWith(
    expect.objectContaining({
      method: 'get',
      url,
      params: personal ? { offset: 0, mine: true } : { offset: 0 },
    }),
  )
  expect(page.text()).toContain('City')
  expect(page.text().includes('Alex')).toBe(!personal)
  await page.get('button[aria-expanded]').trigger('click')
  expect(page.get('.conversation li').text()).toContain(de.acquisition.pending)
  expect(page.find('table').exists()).toBe(false)
  const buttons = page.findAll('.actions button')
  expect(buttons).toHaveLength(!personal && view === 'requests' ? 3 : 2)
  await buttons[personal ? 1 : 0].trigger('click')
  await flushPromises()
  expect(request).toHaveBeenNthCalledWith(
    view === 'requests' ? 3 : 2,
    expect.objectContaining({ url: url + '/abc', method: 'post', data: { action, text: '' } }),
  )
})

it('keeps the seven issue choices separate from request limits and profile rules', async () => {
  const keys = [
    'broken_file',
    'bad_quality',
    'bad_audio',
    'subtitles',
    'wrong_content',
    'wrong_language',
    'other',
  ]
  const actions = Object.fromEntries(keys.map((k) => [k, 'manual']))
  const policy = {
    approve_groups: [],
    quotas: [],
    days: 15,
    assignments: [],
    import_mode: 'register',
    movie_limit: 2,
    show_limit: 4,
  }
  request.mockImplementation(async ({ url, method, data }) => ({
    data:
      method === 'put'
        ? data
        : url.endsWith('/issue-policy')
          ? { actions }
          : { policy, users: [], groups: [] },
  }))
  await show(AcquisitionPolicy)
  const [issues, requests] = page.findAll('.feature-section')
  const choices = issues.findAllComponents(QSelect)
  expect(choices).toHaveLength(7)
  const broken = choices.find((q) => q.props('label') === de.player.reportBrokenFile)
  broken.vm.$emit('update:modelValue', 'download')
  await issues.get('form').trigger('submit')
  await flushPromises()
  await requests.get('form').trigger('submit')
  await flushPromises()
  expect(
    request.mock.calls
      .filter(([op]) => op.method === 'put')
      .map(([{ url, data }]) => ({ url, data })),
  ).toEqual([
    {
      url: '/api/acquisition/issue-policy',
      data: {
        actions: { ...Object.fromEntries(keys.map((k) => [k, 'manual'])), broken_file: 'download' },
      },
    },
    { url: '/api/acquisition/policy', data: policy },
  ])
})
