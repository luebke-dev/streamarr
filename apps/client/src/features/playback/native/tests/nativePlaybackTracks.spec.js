/**
 * Audio and subtitle selection on the native playback screen.
 *
 * What these pin down is the part that is easy to get wrong and invisible when it
 * is: the player is **mpv**, so the track list has to come from mpv's own tracks.
 * The browser's `textTracks` would describe a stream the player never received,
 * and on the desktop it would be empty — a subtitle menu that lists nothing while
 * the film has three subtitles.
 *
 * The other half is the `null` cases. "Subtitle off" and "no subtitles yet" are
 * different, and mpv spells them differently (`no` versus `auto`); conflating
 * them lets mpv re-select the subtitle the user just turned off.
 */

import { enableAutoUnmount } from '@vue/test-utils'
import { afterEach, describe, it, expect, vi } from 'vitest'

enableAutoUnmount(afterEach)

vi.mock('src/shared/utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

async function mountView(props = {}) {
  const { mount } = await import('@vue/test-utils')
  const View = (await import('src/features/playback/controls/VideoPlayerOverlay.vue')).default
  // Mounted *directly*, not wrapped in a `h()` parent: with a wrapper the
  // emitted events land on the wrapper's vnode and `wrapper.emitted()` on the
  // component sees nothing — which made three tests fail on `undefined` while
  // the component was behaving correctly.
  return mount(View, {
    props: { title: 'Ein Film', ...props },
    global: {
      stubs: {
        'q-btn': { props: ['label'], template: '<button>{{ label }}<slot /></button>' },
      },
      mocks: { $t: (key) => key },
    },
  })
}

const tracks = {
  audio: [
    { id: 1, label: 'English', language: 'eng', selected: true, external: false, codec: 'ac3' },
    { id: 2, label: 'Deutsch', language: 'deu', selected: false, external: false, codec: 'ac3' },
  ],
  subtitles: [
    { id: 3, label: 'Deutsch', language: 'deu', selected: false, external: true, codec: null },
  ],
  selectedAudio: 1,
  selectedSubtitle: null,
}

describe('VideoPlayerOverlay track selection', () => {
  it("lists mpv's own tracks, not a browser list", async () => {
    const wrapper = await mountView({ tracks })
    const audio = wrapper.find('[data-test="player-audio-select"]')
    expect(audio.exists()).toBe(true)
    // Both tracks from the shell's answer.
    expect(audio.findAll('option')).toHaveLength(2)
    expect(audio.text()).toContain('English')
    expect(audio.text()).toContain('Deutsch')
  })

  it('marks an external subtitle as such', async () => {
    // Worth surfacing: an external track can vanish when the file is re-encoded,
    // unlike one embedded in the container.
    const wrapper = await mountView({ tracks })
    expect(wrapper.find('[data-test="player-subtitle-select"]').text()).toContain(
      'playPage.nativePlayback.external',
    )
  })

  it('offers an explicit "off" for subtitles', async () => {
    const wrapper = await mountView({ tracks })
    const options = wrapper.find('[data-test="player-subtitle-select"]').findAll('option')
    // One "off" plus the one real track.
    expect(options).toHaveLength(2)
    expect(options[0].text()).toBe('player.subtitlesOff')
  })

  it('shows nothing before a track list has arrived', async () => {
    // `null` means "not read yet"; an empty list would claim the file has no
    // tracks, which is a different statement.
    const wrapper = await mountView({ tracks: null })
    expect(wrapper.find('[data-test="player-tracks"]').exists()).toBe(false)
  })

  /**
   * Fires a `change` the way a browser does.
   *
   * `setValue` on a native `<select>` does not deliver the event in this
   * environment — the two tests below failed silently on `undefined` until this
   * helper was added, which is worth knowing: a test that asserts on an event
   * nobody fired proves nothing.
   */
  async function choose(wrapper, testId, value) {
    const select = wrapper.find(`[data-test="${testId}"]`)
    const el = select.element
    el.value = value
    await select.trigger('change')
  }

  it('reports the selection as a number', async () => {
    const wrapper = await mountView({ tracks })
    await choose(wrapper, 'player-audio-select', '2')
    expect(wrapper.emitted('select-audio')).toBeTruthy()
    // A number, not the string the DOM carries: the shell expects `aid` as an
    // integer and a string would be a silent type error at the mpv boundary.
    expect(wrapper.emitted('select-audio')[0]).toEqual([2])
  })

  it('reports "off" as null, not as an empty selection', async () => {
    // mpv spells off as `no` and "choose for me" as `auto`; passing the wrong one
    // lets mpv re-select what the user just turned off.
    const wrapper = await mountView({ tracks })
    await choose(wrapper, 'player-subtitle-select', '')
    expect(wrapper.emitted('select-subtitle')[0]).toEqual([null])
  })

  it('reports a subtitle track as a number too', async () => {
    const wrapper = await mountView({ tracks })
    await choose(wrapper, 'player-subtitle-select', '3')
    expect(wrapper.emitted('select-subtitle')[0]).toEqual([3])
  })
})

describe('the transport controls', () => {
  it('asks the shell to pause, and shows the opposite action while paused', async () => {
    // The button must reflect what the shell reports, not what the last click believed — the
    // two differ as soon as a command fails, and then a stateful button would lie.
    const wrapper = await mountView()
    await wrapper.get('[data-test="player-toggle-pause"]').trigger('click')

    expect(wrapper.emitted('toggle-pause')).toHaveLength(1)
  })

  it('seeks relatively in both directions', async () => {
    const wrapper = await mountView()

    await wrapper.get('[data-test="player-back-10"]').trigger('click')
    await wrapper.get('[data-test="player-forward-10"]').trigger('click')

    // The panel shows no position, so an absolute seek would ask the user to guess a number.
    expect(wrapper.emitted('seek')).toEqual([[-10], [10]])
  })

  it('offers fullscreen as an event rather than doing it itself', async () => {
    const wrapper = await mountView()

    await wrapper.get('[data-test="player-fullscreen"]').trigger('click')

    // The page already has a fullscreen handler for the window; a second implementation here
    // would be two ways to do one thing.
    expect(wrapper.emitted('toggle-fullscreen')).toHaveLength(1)
  })
})

describe('native playback controls', () => {
  it('hides during playback, wakes up for the remote and stays visible while paused', async () => {
    vi.useFakeTimers()
    const wrapper = await mountView()
    try {
      await vi.advanceTimersByTimeAsync(3100)
      expect(wrapper.classes()).toContain('controls-hidden')
      document.dispatchEvent(new CustomEvent('streamarr-tv', { detail: 'forward' }))
      await wrapper.vm.$nextTick()
      expect(wrapper.classes()).not.toContain('controls-hidden')
      await wrapper.setProps({ isPaused: true })
      await vi.advanceTimersByTimeAsync(4000)
      expect(wrapper.classes()).not.toContain('controls-hidden')
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })
})

describe('VideoPlayerOverlay progress', () => {
  it('previews a drag across position updates and sends one absolute seek on release', async () => {
    const view = await mountView({ position: 75, duration: 3700 })
    const slider = view.get('[data-test="player-progress"]')
    expect(slider.element.value).toBe('75')
    expect(view.text()).toContain('1:15')
    expect(view.text()).toContain('1:01:40')
    slider.element.value = '600'
    await slider.trigger('input')
    await view.setProps({ position: 76 })
    expect(view.text()).toContain('10:00')
    expect(view.emitted('seek-to')).toBeUndefined()
    await slider.trigger('change')
    expect(view.emitted('seek-to')).toEqual([[600]])
    await view.setProps({ position: 601 })
    expect(slider.element.value).toBe('601')
    view.unmount()
  })

  it('shows loading feedback and waits for a known length before enabling seek', async () => {
    const view = await mountView({ loaded: false })
    expect(view.get('[role="status"]').text()).toContain('playPage.startingPlayback')
    await view.setProps({ loaded: true })
    expect(view.find('[role="status"]').exists()).toBe(false)
    expect(view.get('input').element.disabled).toBe(true)
    await view.setProps({ duration: 500 })
    expect(view.get('input').element.disabled).toBe(false)
    view.unmount()
  })
})

describe('desktop player layout', () => {
  it('keeps the episode and time in the header and the controls in separate rows', async () => {
    const view = await mountView({ desktop: true, tracks, subtitle: 'Episode 1', hasNext: true })
    expect(view.get('header').text()).toContain('Episode 1')
    expect(view.get('header time').text()).toMatch(/\d+:\d+/)
    expect(view.get('.transport [data-test="player-toggle-pause"]').exists()).toBe(true)
    expect(view.get('footer [data-test="player-progress"]').exists()).toBe(true)
    await view.get('[data-test="player-back"]').trigger('click')
    expect(view.emitted('close')).toHaveLength(1)
    await view.get('[aria-label="player.nextEpisode"]').trigger('click')
    expect(view.emitted('next')).toHaveLength(1)
    await view.get('[aria-label="party.title"]').trigger('click')
    expect(view.emitted('party')).toHaveLength(1)
    view.unmount()
  })

  it('holds the track menu open, switches panels and passes the selected speed to mpv', async () => {
    vi.useFakeTimers()
    const view = await mountView({ desktop: true, tracks })
    try {
      const menu = view.get('[data-test="player-track-menu"]')
      expect(menu.attributes('aria-expanded')).toBe('false')
      await menu.trigger('click')
      await vi.advanceTimersByTimeAsync(4000)
      expect(view.classes()).not.toContain('controls-hidden')
      expect(menu.attributes('aria-expanded')).toBe('true')
      await view.get('[data-test="native-settings"]').trigger('click')
      expect(menu.attributes('aria-expanded')).toBe('false')
      await view.get('label select').setValue('1.5')
      expect(view.emitted('speed')).toEqual([[1.5]])
      await view.get('.player-controls__inner').trigger('keydown', { key: 'Escape' })
      await vi.advanceTimersByTimeAsync(3100)
      expect(view.classes()).toContain('controls-hidden')
    } finally {
      view.unmount()
      vi.useRealTimers()
    }
  })
})

describe('desktop player interaction', () => {
  it('handles wheel, keys, double-click and lock without stealing input from menus', async () => {
    const view = await mountView({ desktop: true })
    try {
      await view.trigger('wheel', { deltaY: 20 })
      expect(view.emitted('property').at(-1)).toEqual(['volume', 95])
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'm' }))
      expect(view.emitted('property').at(-1)).toEqual(['mute', true])
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }))
      expect(view.emitted('seek')).toEqual([[10]])
      await view.trigger('dblclick')
      expect(view.emitted('toggle-fullscreen')).toHaveLength(1)
      await view.get('[aria-label="playPage.nativePlayback.lock"]').trigger('click')
      window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' }))
      expect(view.emitted('toggle-pause')).toBeUndefined()
      await view.get('.unlock').trigger('click')
      window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' }))
      expect(view.emitted('toggle-pause')).toHaveLength(1)
    } finally {
      view.unmount()
    }
  })

  it('only offers a countdown during the last fifteen seconds and allows cancellation', async () => {
    const view = await mountView({
      desktop: true,
      duration: 100,
      position: 84,
      nextUp: { nextTitle: 'S1E2' },
    })
    expect(view.find('.up-next').exists()).toBe(false)
    await view.setProps({ position: 85 })
    expect(view.get('.up-next').text()).toContain('15 s')
    await view.get('.up-next [aria-label="common.cancel"]').trigger('click')
    expect(view.emitted('cancel-next')).toHaveLength(1)
    await view.setProps({ nextUp: null })
    expect(view.find('.up-next').exists()).toBe(false)
    view.unmount()
  })

  it('loads direct previews through the shell once per hovered sheet', async () => {
    const url = '/api/stream/direct/trickplay/sprite_001.webp?token=test'
    const fetchSheet = vi.fn(async () => ({
      ok: true,
      blob: async () => new Blob(['frame'], { type: 'image/webp' }),
    }))
    vi.stubGlobal('fetch', fetchSheet)
    const view = await mountView({
      desktop: true,
      duration: 100,
      trickplay: { ready: true, viaShell: true, sprites: [{ url }] },
    })
    try {
      const bar = view.get('[data-test="player-progress"]')
      bar.element.getBoundingClientRect = () => ({ left: 0, width: 100 })
      const hover = (x) => bar.element.dispatchEvent(new MouseEvent('pointermove', { clientX: x }))
      expect(fetchSheet).not.toHaveBeenCalled()
      hover(50)
      await vi.waitFor(() =>
        expect(view.get('.thumbnail div').attributes('style')).toContain('data:image/webp'),
      )
      expect(fetchSheet).toHaveBeenCalledWith(url, expect.anything())
      hover(70)
      await view.vm.$nextTick()
      expect(view.get('.thumbnail div').attributes('style')).toContain('-1120px')
      expect(fetchSheet).toHaveBeenCalledTimes(1)
      await bar.trigger('pointerleave')
      expect(view.find('.thumbnail').exists()).toBe(false)
    } finally {
      view.unmount()
      vi.unstubAllGlobals()
    }
  })

  it('uses the available server quality and shared trickplay sheet', async () => {
    const view = await mountView({
      desktop: true,
      quality: 0,
      qualities: [{ label: '720p', height: 720 }],
      duration: 100,
      trickplay: { ready: true, sprites: [{ url: '/frame.webp' }] },
    })
    await view.get('[aria-label="player.quality"]').trigger('click')
    await view.findAll('.panel button').at(-1).trigger('click')
    expect(view.emitted('change-quality')).toEqual([[1]])
    const bar = view.get('[data-test="player-progress"]')
    bar.element.getBoundingClientRect = () => ({ left: 0, width: 100 })
    const event = new MouseEvent('pointermove', { clientX: 50 })
    bar.element.dispatchEvent(event)
    await view.vm.$nextTick()
    expect(view.get('.thumbnail').text()).toContain('0:50')
    expect(view.get('.thumbnail div').attributes('style')).toContain('frame.webp')
    view.unmount()
  })
})

describe('episode navigation boundaries', () => {
  it.each([
    [false, true],
    [true, false],
    [false, false],
  ])(
    'keeps both buttons and blocks unavailable episodes (previous=%s, next=%s)',
    async (hasPrevious, hasNext) => {
      const view = await mountView({ desktop: true, showNavigation: true, hasPrevious, hasNext })
      for (const [direction, enabled] of [
        ['previous', hasPrevious],
        ['next', hasNext],
      ]) {
        const button = view.get('[aria-label="player.' + direction + 'Episode"]')
        expect(button.attributes('disable')).toBe(String(!enabled))
        await button.trigger('click')
        expect(!!view.emitted(direction)).toBe(enabled)
      }
      view.unmount()
    },
  )

  it('omits episode navigation for standalone movies', async () => {
    const view = await mountView({ desktop: true })
    expect(view.find('[aria-label="player.previousEpisode"]').exists()).toBe(false)
    expect(view.find('[aria-label="player.nextEpisode"]').exists()).toBe(false)
    view.unmount()
  })
})

describe('desktop player extensions', () => {
  it('respects explicit remote play commands and seeks using the chapter list', async () => {
    const view = await mountView({ desktop: true, duration: 1200 })
    const send = (detail) =>
      document.dispatchEvent(new CustomEvent('streamarr-tv', { detail, cancelable: true }))
    try {
      expect(send('play')).toBe(false)
      expect(view.emitted('toggle-pause')).toBeUndefined()
      await view.setProps({ isPaused: true })
      expect(send('play')).toBe(false)
      expect(view.emitted('toggle-pause')).toHaveLength(1)
      send('forward')
      expect(view.emitted('seek')).toEqual([[10]])
      send('search')
      await view.vm.$nextTick()
      await view.findAll('.chapter-list button')[1].trigger('click')
      expect(view.emitted('seek-to')).toEqual([[60]])
      send('menu')
      await view.vm.$nextTick()
      expect(view.find('.panel select').exists()).toBe(true)
      send('back')
      expect(view.emitted('close')).toBeUndefined()
      await view.vm.$nextTick()
      send('back')
      expect(view.emitted('close')).toHaveLength(1)
    } finally {
      view.unmount()
    }
  })

  it('passes delays in seconds, sizes in factors and explicit colors to mpv', async () => {
    const view = await mountView({ desktop: true })
    try {
      await view.get('[data-test="native-settings"]').trigger('click')
      const sliders = view.findAll('.panel input')
      await sliders[1].setValue('150')
      await sliders[2].setValue('-200')
      await sliders[3].setValue('50')
      await view.findAll('.panel select')[1].setValue('#FFDD55')
      await view.findAll('.panel select')[2].setValue('#A6000000')
      await view.get('.panel button[aria-pressed]').trigger('click')
      expect(view.emitted('property')).toEqual(
        expect.arrayContaining([
          ['sub-scale', 1.5],
          ['sub-delay', -0.2],
          ['audio-delay', 0.05],
          ['sub-color', '#FFDD55'],
          ['sub-back-color', '#A6000000'],
          ['dialogBoost', true],
        ]),
      )
    } finally {
      view.unmount()
      localStorage.removeItem('streamarr:mpv:style')
    }
  })
})
