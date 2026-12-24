import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import {
  QExpansionItem,
  QItemSection,
  QItemLabel,
  QIcon,
  QSpinner,
  QBtn,
  QLinearProgress,
  QCard,
  QCardSection,
  QCardActions,
} from 'quasar'
import de from 'src/i18n/de-DE'
import DeviceSessionDialog from 'src/features/admin/devices/DeviceSessionDialog.vue'
import { getDeviceSession } from 'src/features/admin/devices/deviceAdmin'
import PlaybackPreview from 'src/features/admin/sessions/PlaybackPreview.vue'
import PlaybackHistory from 'src/features/admin/sessions/PlaybackHistory.vue'
import { playbackScene, getActivityLogs } from 'src/features/admin/system/systemAdminService'
import SessionsPage from 'src/features/admin/sessions/SessionsPage.vue'
import {
  getActivePlaybacks,
  stopActivePlayback,
} from 'src/features/admin/system/systemAdminService'

vi.mock('src/features/gaming/sessions/coordinatorService', () => ({
  gameContainerStats: vi.fn(async () => ({})),
}))
vi.mock('src/features/admin/system/systemAdminService', () => ({
  getActivePlaybacks: vi.fn(),
  stopActivePlayback: vi.fn(async () => ({})),
  cleanupSessions: vi.fn(),
  playbackScene: vi.fn(),
  getActivityLogs: vi.fn(),
}))

it('renders a mixed list, confirms the exact game and leaves device connections off the page', async () => {
  const game = {
    kind: 'game',
    session_id: 'same',
    title: 'Racing',
    content_title: 'Racing',
    devices: 2,
    user_guid: 'a',
    user_name: 'Al',
  }
  const direct = {
    kind: 'direct',
    session_id: 'same',
    content_title: 'Film',
    position: 11,
    duration: 40,
    user_guid: 'a',
  }
  const transcode = { kind: 'transcode', session_id: 't', content_title: 'Episode', user_guid: 'b' }
  const parked = {
    ...game,
    user_guid: 'other',
    session_id: 'paused',
    title: 'Rally',
    content_title: 'Rally',
    devices: 0,
    parked: true,
  }
  getActivePlaybacks.mockResolvedValue({
    sessions: [direct, game, transcode, parked],
    active_count: 3,
    parked_count: 1,
    unavailable: [],
    resources: { tx_bps: 1250000, gpus: [{ name: 'Test GPU', busy: 42 }] },
  })
  const wrapper = mount(SessionsPage, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      components: {
        QExpansionItem,
        QItemSection,
        QItemLabel,
        QIcon,
        QSpinner,
        QBtn,
        QLinearProgress,
        QCard,
        QCardSection,
        QCardActions,
      },
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        RouterLink: { template: '<a><slot /></a>' },
        QDialog: {
          props: ['modelValue'],
          template: '<div v-if="modelValue" role="dialog"><slot /></div>',
        },
      },
    },
  })
  try {
    await flushPromises()
    expect(wrapper.findAll('.playbacks .q-expansion-item')).toHaveLength(4)
    expect(wrapper.text()).toContain('Geparkt · 1')
    expect(wrapper.text()).toContain('Aktive Wiedergaben · 3')
    // Older servers still include host counters in the sessions response.
    expect(wrapper.text()).not.toContain('10.0 Mbit/s')
    expect(wrapper.text()).not.toContain('Test GPU')
    expect(wrapper.text()).toContain('Eindeutige Benutzer · 2')
    expect(wrapper.text()).not.toContain('Geräte-Sitzungen')
    expect(wrapper.text()).toContain('Direktstream')
    await wrapper.get('.game-row .q-item').trigger('click')
    await wrapper.get('.game-row button').trigger('click')
    expect(stopActivePlayback).not.toHaveBeenCalled()
    expect(wrapper.get('[role=dialog]').text()).toContain('Racing')
    await wrapper.get('[role=dialog] .text-negative').trigger('click')
    await flushPromises()
    expect(stopActivePlayback).toHaveBeenCalledWith(game)
    expect(getActivePlaybacks).toHaveBeenCalledTimes(2)
    const row = wrapper.findAll('.game-row')[1]
    await row.get('.q-item').trigger('click')
    expect(row.findAll('button')).toHaveLength(1)
    await row.get('button').trigger('click')
    expect(wrapper.get('[role=dialog]').text()).toContain('geparkte Spiel „Rally“')
    await wrapper.get('[role=dialog] .text-negative').trigger('click')
    await flushPromises()
    expect(stopActivePlayback).toHaveBeenLastCalledWith(parked)
  } finally {
    wrapper.unmount()
  }
})

vi.mock('src/features/admin/devices/deviceAdmin', () => ({ getDeviceSession: vi.fn() }))

it('loads device sessions only on demand and ignores late replies from another device', async () => {
  let finish
  getDeviceSession
    .mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    .mockResolvedValueOnce({ device: { device_id: 'second' } })
  const wrapper = mount(DeviceSessionDialog, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      renderStubDefaultSlot: true,
      stubs: Object.fromEntries(
        [
          'QDialog',
          'QCard',
          'QCardSection',
          'QBtn',
          'QIcon',
          'QSpace',
          'QSeparator',
          'QSpinner',
          'QList',
          'QItem',
          'QItemSection',
          'QItemLabel',
          'QBadge',
          'QChip',
          'QCardActions',
        ].map((name) => [name, true]),
      ),
      directives: { ClosePopup: {} },
    },
  })
  expect(getDeviceSession).not.toHaveBeenCalled()
  wrapper.vm.open({ guid: 'one' })
  wrapper.vm.open({ guid: 'two' })
  await flushPromises()
  finish({ device: { device_id: 'first' } })
  await flushPromises()
  expect(getDeviceSession).toHaveBeenLastCalledWith('two')
  expect(wrapper.text()).toContain('second')
  expect(wrapper.text()).not.toContain('first')
  wrapper.unmount()
})

it('loads the companion frame using the PiP playback identifier', async () => {
  const row = { kind: 'pip', session_id: 'game:video', content_type: 'episode', position: 11 }
  playbackScene.mockResolvedValueOnce(null)
  const wrapper = mount(PlaybackPreview, {
    props: { row, icon: 'movie' },
    global: { stubs: { QIcon: true } },
  })
  await flushPromises()
  expect(playbackScene).toHaveBeenCalledWith('game:video', expect.anything(), true)
  wrapper.unmount()
  playbackScene.mockClear()
})

it('reuses scene images within a seek interval and releases them on unmount', async () => {
  const revoke = vi.fn()
  vi.stubGlobal('URL', { revokeObjectURL: revoke })
  const row = { player_id: 'p', content_type: 'episode', position: 20 }
  playbackScene.mockResolvedValueOnce('blob:first').mockResolvedValueOnce('blob:next')
  const wrapper = mount(PlaybackPreview, {
    props: { row, icon: 'movie' },
    global: { stubs: { QIcon: true } },
  })
  try {
    await flushPromises()
    expect(wrapper.get('img').attributes('src')).toBe('blob:first')
    await wrapper.setProps({ row: { ...row, position: 23 } })
    expect(playbackScene).toHaveBeenCalledOnce()
    await wrapper.setProps({ row: { ...row, position: 31 } })
    await flushPromises()
    expect(revoke).toHaveBeenCalledWith('blob:first')
    expect(wrapper.get('img').attributes('src')).toBe('blob:next')
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
  expect(revoke).toHaveBeenCalledWith('blob:next')
})

it('only fetches history when expanded and renders the reason', async () => {
  getActivityLogs.mockResolvedValue({
    items: [
      {
        guid: '1',
        message: 'Film',
        extra_data: '{"duration_seconds":60,"reason":"encoder_failed"}',
      },
    ],
  })
  const wrapper = mount(PlaybackHistory, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
    },
  })
  try {
    expect(getActivityLogs).not.toHaveBeenCalled()
    wrapper.element.open = true
    await wrapper.trigger('toggle')
    await flushPromises()
    expect(getActivityLogs).toHaveBeenCalledWith({ event_type: 'playback.ended', per_page: 50 })
    expect(wrapper.text()).toContain('Transcodierung fehlgeschlagen')
  } finally {
    wrapper.unmount()
  }
})
