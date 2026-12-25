import { flushPromises, mount } from '@vue/test-utils'
import { Platform } from 'quasar'
import { createPinia, setActivePinia } from 'pinia'
import { computed, h, nextTick, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import TrackCover from 'src/features/music/controls/TrackCover.vue'
import { useTrackCovers } from 'src/features/music/controls/useTrackCovers'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'

const get = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api: { get } }))

const originalTouch = Platform.has.touch
let root, view, player, rail, animate
const tracks = ['one', 'two', 'three'].map((guid) => ({
  guid,
  title: guid,
  albumArt: '/icons/' + guid + '.svg',
}))

beforeEach(() => {
  Platform.has.touch = true
  get.mockReset()
  setActivePinia(createPinia())
  player = useAudioPlayerStore()
  player.$patch({
    queue: tracks.map((track) => ({ ...track })),
    queueIndex: 1,
    currentTrack: { ...tracks[1] },
    repeat: 'off',
    shuffle: false,
  })
})
afterEach(() => {
  root?.unmount()
  root = null
  Platform.has.touch = originalTouch
  vi.restoreAllMocks()
})

function open({ compact = false, active = ref(true), onSkip } = {}) {
  root = mount(
    {
      setup() {
        const track = computed(() => player.currentTrack || player.requestedTrack)
        const { artwork, preview, previewStep } = useTrackCovers(player, track, ref(null))
        return () =>
          h(TrackCover, {
            player,
            artwork: artwork.value,
            track: track.value,
            title: track.value?.title,
            compact,
            active: active.value,
            onSkip,
            placeholder: 'mdi-album',
            preview: preview.value,
            onPreview: previewStep,
          })
      },
    },
    { global: { mocks: { $t: (key) => key } } },
  )
  view = root.getComponent(TrackCover)
  Object.defineProperty(view.get('.cover-stage').element, 'clientWidth', { value: 300 })
  rail = view.get('.cover-rail')
  animate = vi.spyOn(rail.element, 'animate').mockImplementation(() => ({ cancel: vi.fn() }))
}

async function touch(type, x, y = 0) {
  const evt = new Event('touch' + type, { bubbles: true, cancelable: true })
  evt.changedTouches = [{ clientX: 150 + x, clientY: 150 + y }]
  view.element.dispatchEvent(evt)
  await nextTick()
}

it.each([
  [-90, 1, 'three'],
  [90, -1, 'one'],
])('tracks a %i px pan before skipping', async (x, step, neighbor) => {
  open()
  await touch('start', 0)
  await touch('move', x)
  expect(rail.element.style.transform).toContain(x / 3 + '%')
  const preview = rail.get('[aria-hidden="true"] img')
  expect(preview.attributes('src')).toBe('/icons/' + neighbor + '.svg')
  expect(view.emitted('skip')).toBeUndefined()
  await touch('end', x)
  expect(view.emitted('skip')).toEqual([[step]])
  expect(animate).toHaveBeenCalledOnce()
  const [from, to] = animate.mock.calls[0][0]
  expect(from.transform).toContain(x / 3 + '%')
  expect(to.transform).toContain(-step * 105 + '%')
  player.queueIndex += step
  player.currentTrack = player.queue[player.queueIndex]
  await nextTick()
  animate.mock.results[0].value.onfinish()
  await nextTick()
  expect(rail.findAll('.cover')).toHaveLength(1)
  expect(rail.get('img').element).toBe(preview.element)
})

it.each([
  ['short', 35, 0, 'end'],
  ['diagonal', -85, 78, 'end'],
  ['cancelled', -105, 0, 'cancel'],
])('returns to the current cover after a %s gesture', async (_, x, y, finish) => {
  open()
  await touch('start', 0)
  await touch('move', x, y)
  await touch(finish, x, y)
  expect(view.emitted('skip')).toBeUndefined()
  expect(animate.mock.calls[0][0][1].transform).toContain('(0%')
  animate.mock.results[0].value.onfinish()
  await nextTick()
  expect(rail.findAll('.cover')).toHaveLength(1)
  expect(rail.get('img').attributes('src')).toBe(tracks[1].albumArt)
})

it.each([
  [0, 140],
  [2, -140],
])('resists a swipe out of the queue at index %i', async (index, x) => {
  player.$patch({ queueIndex: index, currentTrack: tracks[index], currentTime: 60 })
  open()
  await touch('start', 0)
  await touch('move', x)
  expect(rail.findAll('.cover')).toHaveLength(1)
  expect(Math.abs(parseFloat(rail.element.style.transform.split('(')[1]))).toBeLessThan(12)
  await touch('end', x)
  expect(view.emitted('skip')).toBeUndefined()
  expect(player.currentTime).toBe(60)
})

it('previews the shuffled neighbors when changing direction', async () => {
  player.$patch({ shuffle: true, _shuffleHistory: [2], _upcoming: [0] })
  open()
  await touch('start', 0)
  await touch('move', -90)
  expect(rail.get('[aria-hidden] img').attributes('src')).toBe(tracks[0].albumArt)
  await touch('move', 80)
  expect(rail.get('[aria-hidden] img').attributes('src')).toBe(tracks[2].albumArt)
  await touch('end', 80)
  expect(view.emitted('skip')).toEqual([[-1]])
  expect(player.playOrder).toEqual([2, 1, 0])
})

it('reuses the active album image for the next song and animates even if it is identical', async () => {
  player.$patch({ queueIndex: 2, currentTrack: tracks[2], repeat: 'all' })
  player.currentTrack.albumArt = 'blob:already-loaded'
  player.queue[0].albumArt = player.currentTrack.albumArt
  open()
  await touch('start', 0)
  await touch('move', -110)
  expect(rail.get('[aria-hidden] img').attributes('src')).toBe('blob:already-loaded')
  await touch('end', -110)
  expect(view.emitted('skip')).toEqual([[1]])
  expect(animate).toHaveBeenCalledOnce()
})

it('skips without loading preview art or moving the cover with reduced motion', async () => {
  vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: true })
  open()
  await touch('start', 0)
  await touch('move', 80)
  expect(rail.findAll('.cover')).toHaveLength(1)
  expect(rail.element.style.transform).toContain('(0%')
  await touch('end', 80)
  expect(view.emitted('skip')).toEqual([[-1]])
  expect(animate).not.toHaveBeenCalled()
})

it('does not skip again if the player changes tracks mid-gesture', async () => {
  open()
  await touch('start', 0)
  await touch('move', -80)
  player.currentTrack = tracks[2]
  await touch('end', -80)
  expect(view.emitted('skip')).toBeUndefined()
  expect(rail.findAll('.cover')).toHaveLength(1)
})

it('does not turn a pending gesture into a skip on unmount', async () => {
  open()
  await touch('start', 0)
  await touch('move', -80)
  root.unmount()
  expect(view.emitted('skip')).toBeUndefined()
  root = null
})

it('keeps the authenticated preview alive for playback without another artwork request', async () => {
  get.mockResolvedValue({ data: new Blob(['cover'], { type: 'image/png' }) })
  const release = vi.spyOn(URL, 'revokeObjectURL')
  player.queue[2].albumArt = '/api/media/three/cover'
  open()
  expect(get).not.toHaveBeenCalled()
  await touch('start', 0)
  await touch('move', -125)
  await flushPromises()
  const src = rail.get('[aria-hidden] img').attributes('src')
  expect(src).toMatch(/^blob:/)
  await touch('end', -125)
  player.queueIndex = 2
  player.currentTrack = null
  player.requestedTrack = player.queue[2]
  await nextTick()
  animate.mock.results[0].value.onfinish()
  await nextTick()
  player.currentTrack = player.requestedTrack
  player.requestedTrack = null
  await flushPromises()
  expect(get).toHaveBeenCalledTimes(1)
  expect(rail.get('img').attributes('src')).toBe(src)
  expect(release).not.toHaveBeenCalledWith(src)
  root.unmount()
  root = null
  expect(release).toHaveBeenCalledWith(src)
})

it('cancels the previous animation when a new gesture starts and on close', async () => {
  open()
  await touch('start', 0)
  await touch('move', -12)
  await touch('end', -12)
  const first = animate.mock.results[0].value
  await touch('start', 0)
  await touch('move', -100)
  expect(first.cancel).toHaveBeenCalledOnce()
  expect(first.onfinish).toBeNull()
  await touch('end', -100)
  expect(view.emitted('skip')).toEqual([[1]])
  const second = animate.mock.results[1].value
  root.unmount()
  root = null
  expect(second.cancel).toHaveBeenCalledOnce()
})

function stubPlayback() {
  player._audio = {
    pause: vi.fn(),
    play: vi.fn(() => {
      player.isLoading = false
    }),
    load: vi.fn(),
    removeAttribute: vi.fn(),
    currentTime: 0,
  }
  vi.spyOn(player, '_getAudioUrl').mockResolvedValue('test-source')
}

it.each([true, false])(
  'slides once per automatic advance, including shared art (compact %s)',
  async (compact) => {
    stubPlayback()
    player.queue[2].albumArt = tracks[1].albumArt
    open({ compact })
    player._onTrackEnded()
    await flushPromises()
    expect(animate).toHaveBeenCalledOnce()
    expect(animate.mock.calls[0][0][1].transform).toContain('-105%')
    if (compact)
      expect(rail.findAll('.track-title').map((el) => el.text())).toEqual(['two', 'three'])
    animate.mock.results[0].value.onfinish()
    await nextTick()
    if (compact) expect(rail.get('.track-title').text()).toBe('three')
    player.repeat = 'one'
    player._onTrackEnded()
    await flushPromises()
    expect(animate).toHaveBeenCalledOnce()
  },
)

it('only slides backwards on a real previous command, even when it wraps to the last track', async () => {
  stubPlayback()
  player.$patch({ queueIndex: 0, currentTrack: tracks[0], currentTime: 20, repeat: 'all' })
  open()
  await player.previous()
  expect(player.currentTime).toBe(0)
  expect(animate).not.toHaveBeenCalled()
  await player.previous()
  expect(player.queueIndex).toBe(2)
  expect(animate.mock.calls[0][0][1].transform).toContain('(105%')
  await player.next()
  expect(player.queueIndex).toBe(0)
  expect(animate.mock.calls[1][0][1].transform).toContain('(-105%')
  expect(animate.mock.results[0].value.cancel).toHaveBeenCalledOnce()
  expect(animate).toHaveBeenCalledTimes(2)
})

it('moves the mini title with its cover and promotes both without a second transition', async () => {
  stubPlayback()
  open({ compact: true, onSkip: () => player.next() })
  await touch('start', 0)
  await touch('move', -105)
  expect(rail.get('[aria-hidden] .track-title').text()).toBe('three')
  const arriving = rail.get('[aria-hidden] .mini-cover').element
  expect(rail.get('[aria-hidden]').attributes()).toHaveProperty('inert')
  await touch('end', -105)
  await flushPromises()
  expect(player._getAudioUrl).toHaveBeenCalledOnce()
  expect(animate).toHaveBeenCalledOnce()
  animate.mock.results[0].value.onfinish()
  await nextTick()
  expect(rail.get('.mini-cover').element).toBe(arriving)
  expect(rail.get('.track-title').text()).toBe('three')
  await rail.get('.track-title').trigger('click')
  expect(view.emitted('details')).toEqual([['three']])
})

it('does not replay motion on an inactive mini player, a retry, an artwork change or a queue edit', async () => {
  stubPlayback()
  const active = ref(false)
  open({ compact: true, active })
  await player.next()
  active.value = true
  await nextTick()
  player.currentTrack.albumArt = '/icons/updated.svg'
  player.removeFromQueue(0)
  await nextTick()
  await player.retry()
  await flushPromises()
  expect(animate).not.toHaveBeenCalled()
  expect(rail.get('img').attributes('src')).toBe('/icons/updated.svg')
  expect(rail.get('.track-title').text()).toBe('three')
})

it('does not animate buttons or an automatic change with reduced motion', async () => {
  vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: true })
  stubPlayback()
  open({ compact: true })
  await player.previous()
  player._onTrackEnded()
  await flushPromises()
  expect(animate).not.toHaveBeenCalled()
  expect(rail.get('.track-title').text()).toBe('two')
})
