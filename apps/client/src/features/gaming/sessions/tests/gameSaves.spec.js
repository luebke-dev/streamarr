import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'

import GameSavesDialog from '../GameSavesDialog.vue'

const post = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api: { post } }))
vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key) => key, te: () => true, locale: { value: 'en-US' } }),
}))

const version = '1798377471000000100'
const revision = 'a'.repeat(64)
const state = {
  initialized: true,
  busy: false,
  automatic: false,
  keep: 3,
  bytes: 42,
  versions: [{ version, kind: 'manual', created_at: '2026-01-03T11:00:00Z', files: 1, bytes: 42 }],
}
const preview = { version, revision, replaced: 1, added: 0, files: [] }

async function dialog(response = state) {
  post.mockResolvedValueOnce({ data: response })
  const wrapper = mount(GameSavesDialog, {
    props: { guid: 'chosen', title: 'This game' },
    global: {
      directives: { closePopup: {} },
      stubs: {
        QDialog: { template: '<div><slot /></div>' },
        QBtn: {
          props: ['disable', 'label'],
          template: '<button :disabled="disable">{{ label }}</button>',
        },
        QItem: {
          props: ['disable'],
          template: '<button class="version" :disabled="disable"><slot /></button>',
        },
      },
    },
  })
  await flushPromises()
  expect(post).toHaveBeenCalledWith(
    '/api/coordinator/saves/chosen',
    { action: 'status' },
    expect.anything(),
  )
  return wrapper
}

beforeEach(() => post.mockReset())

it('only sends a restore after preview and confirmation for the selected version', async () => {
  const view = await dialog()
  post.mockResolvedValueOnce({ data: { ...state, preview } })
  expect(view.find('[data-test="confirm-restore"]').exists()).toBe(false)
  await view.get('.version').trigger('click')
  await flushPromises()
  expect(post.mock.calls.map((call) => call[1])).toEqual([
    { action: 'status' },
    { action: 'preview', version },
  ])
  post.mockResolvedValueOnce({ data: { error: 'changed' } })
  await view.get('[data-test="confirm-restore"]').trigger('click')
  await flushPromises()
  expect(post.mock.calls[2][1]).toEqual({ action: 'restore', version, revision, confirmed: true })
  expect(view.get('[role="alert"]').text()).toBe('gameSaves.changed')
  expect(view.find('[data-test="confirm-restore"]').exists()).toBe(false)
})

it('locks changes to saves during play but still shows storage and retention', async () => {
  const view = await dialog({ ...state, busy: true })
  expect(view.text()).toContain('gameSaves.busy')
  expect(view.text()).toContain('42 B')
  expect(view.get('.version').element.disabled).toBe(true)
  expect(view.get('[data-test="save-now"]').element.disabled).toBe(true)
})

it('does not send a restore when the save already matches', async () => {
  const view = await dialog()
  post.mockResolvedValueOnce({ data: { ...state, preview: { ...preview, replaced: 0 } } })
  await view.get('.version').trigger('click')
  await flushPromises()
  expect(view.text()).toContain('gameSaves.same')
  expect(view.find('[data-test="confirm-restore"]').exists()).toBe(false)
})

it('shows a useful message without exposing a host path', async () => {
  const view = await dialog({ error: 'host_managed' })
  expect(view.get('[role="alert"]').text()).toBe('gameSaves.host_managed')
  expect(view.find('[data-test="save-now"]').exists()).toBe(false)
})
