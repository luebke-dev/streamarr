import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import MediaTrailers from '../MediaTrailers.vue'

const services = vi.hoisted(() => ({ getTrailerPlayback: vi.fn(), playTrailer: vi.fn() }))
const notify = vi.hoisted(() => vi.fn())
vi.mock('src/features/library/mediaService', () => services)
vi.mock('src/features/playback/usePlay', () => ({ getDirectFileUrl: (token) => '/test/' + token }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (original) => ({ ...(await original()), useQuasar: () => ({ notify }) }))

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})
afterEach(() => vi.useRealTimers())

async function render(state) {
  services.getTrailerPlayback.mockResolvedValue(state)
  const view = mount(MediaTrailers, {
    props: { itemGuid: 'movie' },
    global: {
      stubs: {
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot/></div>' },
      },
    },
  })
  await flushPromises()
  return view
}

it('hides the action without a match and never transfers on page load', async () => {
  const view = await render(null)
  expect(view.find('button').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(16000)
  expect(services.getTrailerPlayback).toHaveBeenCalledTimes(1)
  expect(services.playTrailer).not.toHaveBeenCalled()
})

it('one watch action waits for the server to prepare the trailer and plays the local token', async () => {
  const view = await render('on_demand')
  services.playTrailer
    .mockResolvedValueOnce({ status: 'preparing' })
    .mockResolvedValueOnce({ status: 'ready', token: 'ephemeral' })
  expect(services.playTrailer).not.toHaveBeenCalled()
  await view.get('button[aria-label="trailersPage.watch"]').trigger('click')
  await flushPromises()
  expect(services.playTrailer).toHaveBeenCalledWith('movie', expect.any(AbortSignal))
  expect(view.text()).toContain('trailersPage.preparing')
  services.getTrailerPlayback.mockResolvedValue('preparing')
  await vi.advanceTimersByTimeAsync(2500)
  expect(services.playTrailer).toHaveBeenCalledTimes(1)
  services.getTrailerPlayback.mockResolvedValue('ready')
  await vi.advanceTimersByTimeAsync(2500)
  await flushPromises()
  expect(view.get('video').attributes('src')).toBe('/test/ephemeral')
  await view.get('video').trigger('ended')
  expect(view.find('video').exists()).toBe(false)
  expect(services.playTrailer).toHaveBeenCalledTimes(2)
})

it('does not open a late playback after leaving the dialog', async () => {
  const view = await render('ready')
  let finish
  services.playTrailer.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  await view.get('button').trigger('click')
  await view.get('button[aria-label="common.close"]').trigger('click')
  expect(services.playTrailer.mock.calls[0][1].aborted).toBe(true)
  finish({ status: 'ready', token: 'late' })
  await flushPromises()
  expect(view.find('video').exists()).toBe(false)
})

it('handles denied or expired access without a direct provider link', async () => {
  const view = await render('ready')
  services.playTrailer.mockRejectedValue({ response: { status: 403 } })
  await view.get('button').trigger('click')
  await flushPromises()
  expect(notify).toHaveBeenCalledWith({ type: 'negative', message: 'trailersPage.unavailable' })
  expect(view.find('video').exists()).toBe(false)
  expect(view.find('a').exists()).toBe(false)
})
