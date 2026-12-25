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

function open() {
  root = mount({
    setup() {
      const track = computed(() => player.currentTrack)
      const { artwork, preview, previewStep } = useTrackCovers(player, track, ref(null))
      return () =>
        h(TrackCover, {
          player,
          artwork: artwork.value,
          label: 'Current',
          placeholder: 'mdi-album',
          preview: preview.value,
          onPreview: previewStep,
        })
    },
  })
  view = root.getComponent(TrackCover)
  Object.defineProperty(view.element, 'clientWidth', { value: 300 })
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
