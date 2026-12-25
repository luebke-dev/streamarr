import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import PlaybackSection from 'src/features/account/playback/PlaybackSection.vue'

const store = vi.hoisted(() => ({
  fetchPlaybackPreferences: vi.fn(),
  updatePlaybackPreferences: vi.fn(async prefs => prefs),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => store }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: key => key }) }))

it('preserves a mixed legacy choice on intro changes and writes both modes on credits changes', async () => {
  const mixed = { skip_intro_mode: 'button', skip_outro_mode: 'auto', skip_credits_mode: 'disabled' }
  store.fetchPlaybackPreferences.mockResolvedValue({ ...mixed, music_replaygain: 'track' })
  const card = { template: '<div><slot /></div>' }
  const select = { name: 'QSelect', props: ['modelValue', 'displayValue'], template: '<select />' }
  const view = mount(PlaybackSection, {
    global: {
      mocks: { $t: key => key },
      stubs: { QCard: card, QCardSection: card, QSelect: select, QIcon: true },
    },
  })
  await flushPromises()
  const fields = view.getComponent({ name: 'PlaybackSkipFields' }).findAllComponents(select)
  expect(fields).toHaveLength(2)
  expect(fields[1].props('displayValue')).toBe('settings.skipMixed')
  fields[0].vm.$emit('update:modelValue', 'auto')
  await flushPromises()
  expect(store.updatePlaybackPreferences).toHaveBeenLastCalledWith({ ...mixed, skip_intro_mode: 'auto' })
  fields[1].vm.$emit('update:modelValue', 'button')
  await flushPromises()
  expect(store.updatePlaybackPreferences).toHaveBeenLastCalledWith({
    skip_intro_mode: 'auto', skip_outro_mode: 'button', skip_credits_mode: 'button',
  })
  expect(fields[1].props('modelValue')).toBe('button')
  const music = view.getComponent({ name: 'MusicPlaybackFields' })
  music.getComponent(select).vm.$emit('update:modelValue', 'album')
  await flushPromises()
  expect(store.updatePlaybackPreferences).toHaveBeenLastCalledWith({ music_replaygain: 'album' })
  expect(fields[1].props('modelValue')).toBe('button')
  view.unmount()
})
