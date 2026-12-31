import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { seekRegions } from 'src/features/playback/controls/useSeekTimeline'
import NativePlaybackView from 'src/features/playback/native/NativePlaybackView.vue'

const get = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api: { get } }))

it('renders all intros only once, clips ends and ignores invalid ranges', () => {
  const markers = [
    { marker_type: 'intro', start: 0, end: 10 },
    { marker_type: 'intro', start: 15, end: 18 },
    { marker_type: 'intro', start: 45, end: 30 },
    { marker_type: 'intro', start: null, end: 35 },
    { marker_type: 'outro', start: 80, end: 110 },
    { marker_type: 'song', start: 80, end: 90 },
  ]
  expect(seekRegions(markers, 0)).toEqual([])
  expect(seekRegions(markers, 100)).toEqual([
    { type: 'intro', start: 0, end: 10 },
    { type: 'intro', start: 15, end: 18 },
    { type: 'outro', start: 80, end: 100 },
  ])
})

it('displays chapters before opening any panel and drops old results across episodes', async () => {
  let resolveFirst
  get
    .mockReturnValueOnce(
      new Promise((resolve) => {
        resolveFirst = resolve
      }),
    )
    .mockResolvedValueOnce({
      data: [
        { start_seconds: 0 },
        { start_seconds: 50, title: 'Paris' },
        { start_seconds: 50, title: 'Paris' },
        { start_seconds: 100 },
      ],
    })
  const view = mount(NativePlaybackView, {
    props: {
      itemGuid: 'first',
      title: 'Episode',
      duration: 100,
      position: 56,
      loaded: true,
      markers: [
        { marker_type: 'intro', start: 0, end: 5 },
        { marker_type: 'outro', start: 55, end: 75 },
        { marker_type: 'credits', start: 90 },
      ],
    },
    global: { stubs: { 'q-btn': true }, mocks: { $t: (key) => key } },
  })
  await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(1))
  await view.setProps({ itemGuid: 'second' })
  await vi.waitFor(() => expect(view.findAll('.seek-markers .chapter')).toHaveLength(1))
  resolveFirst({ data: [{ start_seconds: 12 }] })
  await flushPromises()
  expect(view.get('.chapter').element.style.left).toBe('50%')
  expect(view.get('.intro').element.style.width).toBe('5%')
  expect(view.get('.outro').element.style.width).toBe('20%')
  expect(view.get('.credits').element.style.width).toBe('10%')
  expect(view.get('[data-test="player-progress"]').attributes('aria-valuetext')).toContain(
    'markers.types.credits · Paris',
  )
  await view.setProps({ offline: true, markers: null, itemGuid: 'third' })
  expect(view.find('.seek-markers').exists()).toBe(false)
  expect(get).toHaveBeenCalledTimes(2)
  view.unmount()
})

it('uses the entire movie timeline for web seeks even after a transcode offset', async () => {
  const { createPinia } = await import('pinia')
  const { createI18n } = await import('vue-i18n')
  const { default: Controls } =
    await import('src/features/playback/controls/CustomPlayerControls.vue')
  get.mockResolvedValueOnce({ data: [{ start_seconds: 25, title: 'Paris' }] })
  const view = mount(Controls, {
    props: {
      itemGuid: 'movie',
      playerState: { totalDuration: 200, transcodeStartPosition: 60 },
      markers: [{ marker_type: 'intro', start: 10, end: 20 }],
    },
    global: {
      plugins: [createPinia(), createI18n({ legacy: false, missingWarn: false })],
      stubs: {
        StreamInfoDialog: true,
        EpisodeNavTooltip: true,
        PlayerPickerMenu: true,
        PlayerSecondaryActions: true,
        'q-btn': true,
        'q-icon': true,
        'q-slider': true,
        'q-tooltip': true,
        'q-menu': true,
      },
    },
  })
  await vi.waitFor(() => expect(view.get('.chapter').element.style.left).toBe('12.5%'))
  expect(view.get('.intro').element.style.left).toBe('5%')
  const track = view.get('footer [data-test="player-progress"]')
  expect(track.element.value).toBe('60')
  await view.get('.transport [data-test="player-forward-10"]').trigger('click')
  await view.get('.transport [data-test="player-back-10"]').trigger('click')
  expect(view.emitted('seek')).toEqual([[70], [50]])
  track.element.value = '120'
  await track.trigger('input')
  expect(view.get('.elapsed').text()).toContain('2:00')
  expect(view.emitted('seek')).toHaveLength(2)
  await track.trigger('change')
  expect(view.emitted('seek')).toEqual([[70], [50], [120]])
  view.unmount()
})

it('shows only the real forward buffer on the full timeline, including after a seek', async () => {
  const view = mount(NativePlaybackView, {
    props: {
      title: 'Episode',
      duration: 200,
      position: 100,
      loaded: true,
      desktop: true,
      bufferedSeconds: 30,
    },
    global: { stubs: { 'q-btn': true }, mocks: { $t: (key) => key } },
  })
  const slider = view.get('[data-test="player-progress"]').element
  expect(slider.style.getPropertyValue('--buffered')).toBe('65%')
  await view.setProps({ position: 198 })
  expect(slider.style.getPropertyValue('--buffered')).toBe('100%')
  await view.setProps({ bufferedSeconds: 0 })
  expect(slider.style.getPropertyValue('--buffered')).toBe('0%')
  view.unmount()
})
