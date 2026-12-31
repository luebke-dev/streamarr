import { mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { useVideoPlayerStore } from 'src/features/playback/videoPlayer'
import VideoPlayerOverlay from 'src/features/playback/controls/VideoPlayerOverlay.vue'
import BrowserPlaybackAdapter from '../BrowserPlaybackAdapter.vue'
import PlayerControls from '../PlayerControls.vue'

let view
afterEach(() => {
  view?.unmount()
  vi.useRealTimers()
})

function render(component, props, attachTo) {
  view = mount(component, {
    attachTo,
    props,
    global: {
      plugins: [createPinia()],
      mocks: { $t: (key, values) => (values?.rate ? key + ' ' + values.rate : key), $n: String },
      stubs: {
        EpisodeNavTooltip: true,
        'q-btn': { template: '<button><slot /></button>' },
        'q-icon': true,
        'q-tooltip': true,
      },
    },
  })
  return view
}

const pad = (detail) =>
  document.dispatchEvent(new CustomEvent('streamarr-tv', { detail, cancelable: true }))

it.each(['desktop', 'web', 'android'])(
  'uses the same controls for %s playback',
  async (platform) => {
    const title = 'Series · S01E02'
    const subtitle = 'The Second Episode'
    const desktop = platform === 'desktop'
    const native = platform !== 'web'
    const props = native
      ? { desktop, title, subtitle, duration: 100, position: 87, hasNext: true }
      : {
          title,
          subtitle,
          playerState: { totalDuration: 100, streamPosition: 87, isPlaying: true },
          hasNext: true,
        }
    render(native ? VideoPlayerOverlay : BrowserPlaybackAdapter, {
      ...props,
      canParty: false,
      nextUp: { nextTitle: 'The Third Episode' },
    })

    expect(view.findComponent(PlayerControls).exists()).toBe(true)
    expect(view.get('header h2').text()).toBe(title)
    expect(view.get('header').text()).toContain(subtitle)
    expect(view.get('.transport [data-tv-default]').attributes('aria-label')).toBe('common.pause')
    await view.get('.transport [data-tv-default]').trigger('click')
    expect(view.emitted(native ? 'toggle-pause' : 'toggle-play')).toHaveLength(1)
    await view.get('.transport [aria-label="player.nextEpisode"]').trigger('click')
    expect(view.findComponent(VideoPlayerOverlay).emitted('next')).toHaveLength(1)
    expect(view.get('footer .elapsed').text()).toContain('1:27')
    expect(view.get('.up-next').text()).toContain('13 s')
    await view.get('.up-next [aria-label="common.cancel"]').trigger('click')
    expect(view.findComponent(VideoPlayerOverlay).emitted('cancel-next')).toHaveLength(1)
    expect(view.find('[aria-label="party.title"]').exists()).toBe(false)
    await view.setProps({ canParty: true })
    await view.get('[aria-label="party.title"]').trigger('click')
    expect(view.findComponent(VideoPlayerOverlay).emitted('party')).toHaveLength(1)
  },
)

it.each(['desktop', 'web', 'android'])(
  'keeps the common media and tool buttons in order on %s',
  async (platform) => {
    const native = platform !== 'web'
    const favorite = vi.fn()
    const identify = vi.fn()
    const report = vi.fn()
    render(native ? VideoPlayerOverlay : BrowserPlaybackAdapter, {
      ...(native && { desktop: platform === 'desktop', tracks: { audio: [], subtitles: [] } }),
      mediaState: { isFavorited: false },
      canParty: true,
      onToggleFavorite: favorite,
      onIdentifySong: identify,
      onReportProblem: report,
    })
    const header = view.findAll('header button')
    expect(header.map((button) => button.attributes('aria-label'))).toEqual([
      'common.back',
      'common.addToFavorites',
      'player.identifySong',
      'player.reportProblem',
    ])
    expect(
      view.findAll('.tools-end button').map((button) => button.attributes('aria-label')),
    ).toEqual([
      'playPage.nativePlayback.lock',
      'playPage.nativePlayback.fill',
      'player.quality',
      'party.title',
      'player.audioTrack & player.subtitles',
      'player.streamInfo',
      'userMenu.settings',
      'player.fullscreen',
    ])
    for (const button of header.slice(1)) await button.trigger('click')
    expect(favorite).toHaveBeenCalledOnce()
    expect(identify).toHaveBeenCalledOnce()
    expect(report).toHaveBeenCalledOnce()
    await view.setProps({ mediaState: { isFavorited: true, identifyingLoading: true } })
    expect(header[1].attributes('aria-pressed')).toBe('true')
    expect(header[1].attributes('aria-label')).toBe('common.removeFromFavorites')
    expect(header[2].attributes('loading')).toBe('true')
    await view.setProps({ offline: true })
    expect(header.slice(1).every((btn) => btn.attributes('disable') === 'true')).toBe(true)
    expect(view.find('[aria-label="playPage.nativePlayback.transfer"]').exists()).toBe(false)
  },
)

it('applies common picture and speed settings to the current browser video', async () => {
  const el = document.createElement('video')
  render(BrowserPlaybackAdapter, { playerState: { videoElement: el, totalDuration: 120 } })
  await view.get('[aria-label="playPage.nativePlayback.fill"]').trigger('click')
  expect(el.style.objectFit).toBe('cover')
  await view.get('[aria-label="userMenu.settings"]').trigger('click')
  await view.get('.panel:not([hidden]) select').setValue('1.5')
  expect(el.playbackRate).toBe(1.5)
  await view.get('.panel:not([hidden]) input').setValue('25')
  expect(el.style.filter).toBe('brightness(1.25)')
  await view.get('.panel button[icon="mdi-restart"]').trigger('click')
  expect(view.emitted('seek')).toEqual([[0]])
})

it('maps browser list positions to audio streams and distinguishes subtitle zero from off', async () => {
  const subtitle = { kind: 'subtitles', label: 'Deutsch', mode: 'disabled' }
  const player = { textTracks: () => [subtitle], on: vi.fn(), off: vi.fn() }
  render(BrowserPlaybackAdapter, { playerState: { player } })
  const store = useVideoPlayerStore()
  store.audioTracks = [
    { streamIndex: 4, label: 'Deutsch' },
    { streamIndex: 7, label: 'English' },
  ]
  store.currentAudioStreamIndex = 7
  store.subtitleTracks = [{ source: 'embedded', label: 'Deutsch', index: 0 }]
  await view.get('[data-test="player-track-menu"]').trigger('click')
  const audio = view.get('#player-audio-track')
  expect(audio.element.value).toBe('1')
  await audio.setValue('0')
  expect(view.emitted('change-audio-track')).toEqual([[4]])
  const subtitles = view.get('#player-subtitle-track')
  await subtitles.setValue('0')
  expect(subtitle.mode).toBe('showing')
  await subtitles.setValue('')
  expect(subtitle.mode).toBe('disabled')
})

it('keeps the web track selector visible and leaves navigation to the page in mini mode', async () => {
  vi.useFakeTimers()
  render(BrowserPlaybackAdapter, {
    playerState: { isPlaying: true, streamPosition: 5, totalDuration: 12 },
  })
  await view.get('[data-test="player-track-menu"]').trigger('click')
  await vi.advanceTimersByTimeAsync(4000)
  expect(view.classes()).not.toContain('controls-hidden')
  expect(pad('back')).toBe(false)
  await view.vm.$nextTick()
  expect(view.get('[data-test="player-track-menu"]').attributes('aria-expanded')).toBe('false')
  expect(view.emitted('back')).toBeUndefined()
  pad('rewind')
  pad('forward')
  expect(view.emitted('seek')).toEqual([[0], [12]])
  await view.setProps({ mini: true })
  expect(pad('forward')).toBe(true)
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k' }))
  expect(view.emitted('toggle-play')).toBeUndefined()
})

it('focuses the selected quality and backs out of the panel before desktop fullscreen', async () => {
  const rect = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue(new DOMRect(0, 0, 80, 40))
  try {
    render(
      VideoPlayerOverlay,
      {
        desktop: true,
        fullscreen: true,
        quality: 1,
        qualities: [{ label: '1080p' }, { label: '720p' }],
      },
      document.body,
    )
    view.get('[aria-label="player.quality"]').element.focus()
    pad('activate')
    await view.vm.$nextTick()
    expect(document.activeElement).toBe(view.get('.panel button[aria-current="true"]').element)
    pad('back')
    await view.vm.$nextTick()
    expect(view.emitted('toggle-fullscreen')).toBeUndefined()
    pad('back')
    expect(view.emitted('toggle-fullscreen')).toHaveLength(1)
    expect(view.emitted('close')).toBeUndefined()
  } finally {
    rect.mockRestore()
  }
})

// Exercise the actual single reader, from standard button positions through
// all three input paths. Never dispatch a synthetic player command for these tests.
it.each(['desktop', 'web', 'android'])(
  'maps gamepads directly during %s playback',
  async (platform) => {
    const { useCouchMode } = await import('src/shared/navigation/useCouchMode')
    const runtime = await import('src/platform/runtime')
    const shell = await import('src/platform/desktop/shell')
    const desktop = platform === 'desktop'
    const android = platform === 'android'
    const native = desktop || android
    const remove = vi.fn()
    let onPad
    if (android) {
      window.Capacitor = {
        Plugins: {
          StreamarrPlayer: {
            addListener: vi.fn(async (name, callback) => {
              if (name === 'player:pad') onPad = callback
              return { remove }
            }),
            videoMetrics: vi.fn().mockResolvedValue({}),
          },
        },
      }
    }
    const sample = {
      index: 0,
      mapping: 'standard',
      axes: [0, 0, 0, 0],
      buttons: [],
      triggers: native ? [0, 0] : undefined,
    }
    const browser = vi.fn(() => [sample])
    vi.useFakeTimers()
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    vi.spyOn(runtime, 'isDesktopApp').mockReturnValue(desktop)
    const sdl = vi.spyOn(shell, 'desktopPads').mockResolvedValue([sample])
    vi.stubGlobal('navigator', { getGamepads: browser, maxTouchPoints: 0 })
    let couch
    const reader = mount(
      {
        setup() {
          couch = useCouchMode()
        },
        template: '<div data-tv-shell></div>',
      },
      { attachTo: document.body },
    )
    const press = async (index, hold = 50) => {
      const set = (down) => {
        if (android) {
          sample.buttons[index] = down
          if ([6, 7].includes(index)) sample.triggers[index - 6] = down ? 255 : 0
          onPad({
            player: 0,
            buttons: sample.buttons,
            sticks: sample.axes,
            triggers: sample.triggers,
          })
        } else if (desktop && [6, 7].includes(index)) sample.triggers[index - 6] = Number(down)
        else sample.buttons[index] = { pressed: down, value: Number(down) }
      }
      set(true)
      await vi.advanceTimersByTimeAsync(hold)
      set(false)
      await vi.advanceTimersByTimeAsync(55)
    }
    try {
      render(
        native ? VideoPlayerOverlay : BrowserPlaybackAdapter,
        native
          ? {
              desktop,
              position: 80,
              duration: 300,
              hasNext: true,
              tracks: { audio: [], subtitles: [] },
            }
          : {
              playerState: {
                totalDuration: 300,
                transcodeStartPosition: 60,
                streamPosition: 20,
                isPlaying: true,
              },
              hasNext: true,
            },
      )
      const seeks = () => view.emitted(native ? 'seek-to' : 'seek')
      const toggles = () => view.emitted(native ? 'toggle-pause' : 'toggle-play')
      const next = () => view.findComponent(VideoPlayerOverlay).emitted('next')
      await vi.advanceTimersByTimeAsync(3200)
      expect(view.classes()).toContain('controls-hidden')
      await press(0, android ? 1 : 50)
      expect(toggles()).toHaveLength(1)
      expect(view.classes()).not.toContain('controls-hidden')
      expect(couch.hints.value.keys).toContainEqual(['RT', 'player.nextEpisode'])
      expect(couch.hints.value.keys.some(([key]) => key.includes('LT'))).toBe(false)
      await press(15)
      await press(5)
      expect(seeks()).toBeUndefined()
      expect(view.get('.thumbnail').text()).toContain('2:30')
      expect(couch.hints.value.keys).toContainEqual(['B', 'common.cancel'])
      await press(1)
      expect(view.find('.thumbnail').exists()).toBe(false)
      expect(view.emitted('close')).toBeUndefined()
      expect(view.emitted('back')).toBeUndefined()
      await press(14)
      await press(14)
      expect(seeks()).toBeUndefined()
      await press(0)
      expect(seeks()).toEqual([[60]])
      expect(toggles()).toHaveLength(1)
      await press(2)
      expect(view.get('[data-test="player-track-menu"]').attributes('aria-expanded')).toBe('true')
      await press(7)
      expect(next()).toBeUndefined()
      await press(1)
      await press(3)
      expect(view.get('.chapter-list').text()).toContain('1:00')
      await press(1)
      expect(view.find('.chapter-list').exists()).toBe(false)
      await press(6)
      expect(view.findComponent(VideoPlayerOverlay).emitted('previous')).toBeUndefined()
      const popup = document.body.appendChild(document.createElement('div'))
      popup.className = 'q-menu'
      popup.getClientRects = () => [{ width: 100, height: 100 }]
      try {
        await press(7)
        await press(0)
        expect(next()).toBeUndefined()
        expect(toggles()).toHaveLength(1)
      } finally {
        popup.remove()
      }
      await press(7, 900)
      expect(next()).toHaveLength(1)
      await view.setProps({ playlist: true, hasPrevious: true })
      await press(6, 750)
      expect(view.findComponent(VideoPlayerOverlay).emitted('previous')).toHaveLength(1)
      expect(couch.hints.value.keys).toContainEqual(['LT', 'player.previousItem'])
      expect(couch.hints.value.keys).toContainEqual(['RT', 'player.nextItem'])
      expect(view.find('[aria-label="player.nextItem"]').exists()).toBe(true)
      await press(15)
      expect(view.get('.thumbnail').text()).toContain('1:30')
      if (android) onPad({ disconnected: true, player: 0 })
      browser.mockReturnValue([])
      sdl.mockResolvedValue([])
      await vi.advanceTimersByTimeAsync(150)
      expect(view.find('.thumbnail').exists()).toBe(false)
      expect(couch.hints.value).toBeNull()
      expect(seeks()).toEqual([[60]])
      if (android) {
        expect(browser).not.toHaveBeenCalled()
        view.unmount()
        await vi.advanceTimersByTimeAsync(1)
        expect(remove).toHaveBeenCalled()
      } else expect(desktop ? sdl : browser).toHaveBeenCalled()
      expect(desktop ? browser : sdl).not.toHaveBeenCalled()
    } finally {
      reader.unmount()
      if (android) delete window.Capacitor
      vi.unstubAllGlobals()
      vi.restoreAllMocks()
    }
  },
)

it('checks the delivered quality instead of the active 4K source and follows confirmed swaps', async () => {
  const events = {}
  const player = {
    on: vi.fn(),
    off: vi.fn(),
    qualityLevels: () => ({
      0: { enabled: true },
      length: 1,
      on: (name, fn) => {
        events[name] = fn
      },
      off: vi.fn(),
    }),
  }
  const state = (resolution) => ({
    player,
    streamInfo: {
      source_file: { file_guid: 'wide', width: 3840, height: 1740 },
      transcoding: { resolution, max_height: 1080 },
    },
  })
  render(BrowserPlaybackAdapter, { playerState: state('1920x1080') })
  const store = useVideoPlayerStore()
  store.qualityLevels = [
    { label: '4K', height: 2160, source: 'file', is_current: true, file_guid: 'wide' },
    { label: '1080p', height: 1080, source: 'transcode' },
    { label: '720p', height: 720, source: 'transcode' },
  ]
  const toggle = () => view.get('[aria-label="player.quality"]').trigger('click')
  const selected = () => view.get('.panel button[aria-current="true"]').attributes('label')
  await toggle()
  events.change?.()
  await view.vm.$nextTick()
  expect(selected()).toBe('1080p')
  expect(view.get('.panel button[label="4K"]').attributes('disable')).toBe('true')
  await view.get('.panel button[label="720p"]').trigger('click')
  expect(view.emitted('select-quality')).toEqual([[store.qualityLevels[2]]])
  await toggle()
  expect(selected()).toBe('1080p')
  await view.setProps({ playerState: state('1280x720') })
  expect(selected()).toBe('720p')
  // An unrelated track reload must not put the check mark back on the source.
  store.qualityLevels = [...store.qualityLevels]
  await view.vm.$nextTick()
  expect(selected()).toBe('720p')
})

it('distinguishes a transcode from another local file at the same height', async () => {
  const state = (id, resolution) => ({
    streamInfo: { source_file: { file_guid: id }, transcoding: { resolution } },
  })
  render(BrowserPlaybackAdapter, { playerState: state('wide', '1920x1080') })
  const store = useVideoPlayerStore()
  store.qualityLevels = [
    { label: '4K', height: 2160, file_guid: 'wide', source: 'file', is_current: true },
    { label: '1080p', height: 1080, file_guid: 'second', source: 'file' },
  ]
  await view.get('[aria-label="player.quality"]').trigger('click')
  const active = () => view.get('.panel button[aria-current="true"]')
  expect(active().attributes('label')).toBe('1080p')
  expect(active().text()).toContain('player.transcode')
  await view.setProps({ playerState: state('second', null) })
  expect(active().attributes('label')).toBe('1080p')
  expect(active().text()).not.toContain('player.transcode')
  await view.setProps({ playerState: state('wide', null) })
  expect(active().attributes('label')).toBe('4K')
})

it('shows the encoder ceiling only for encoded video in the shared info panel', async () => {
  render(VideoPlayerOverlay, { videoBitrateLimit: 3472000, transcoding: true })
  await view.get('[aria-label="player.streamInfo"]').trigger('click')
  expect(view.get('.panel').text()).toContain('player.videoLimit 3.472')
  await view.setProps({ videoBitrateLimit: null, transcoding: false })
  expect(view.get('.panel').text()).not.toContain('player.videoLimit')
})
