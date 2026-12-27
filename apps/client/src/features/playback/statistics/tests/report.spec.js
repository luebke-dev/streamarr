import { mount, flushPromises } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { afterEach, expect, it, vi } from 'vitest'
import de from 'src/i18n/de-DE/playback'
import { api } from 'src/shared/api/client'
import PlaybackStatistics from '../PlaybackStatistics.vue'
import { fetchStatistics, timelineGroups, usageTime } from '../report'

vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn() } }))

afterEach(() => vi.resetAllMocks())

function day(i) {
  return {
    date: new Date(Date.UTC(2025, 9, i + 1)).toISOString().slice(0, 10),
    plays: 3,
    seconds: 3600,
  }
}

it.each([
  [7, 7],
  [30, 30],
  [90, 14],
  [365, 12],
])('buckets %i calendar days without losing boundary days', (days, n) => {
  const timeline = Array.from({ length: days }, (_, i) => day(i))
  const groups = timelineGroups(timeline, 'de-DE')
  expect(groups).toHaveLength(n)
  expect(groups.reduce((total, d) => total + d.plays, 0)).toEqual(days * 3)
  expect(groups.reduce((total, d) => total + d.seconds, 0)).toEqual(days * 3600)
})
it('keeps hours above a full day and small measurements readable', () => {
  expect(usageTime(90061, 'en-US')).toBe('25h 1m')
  expect(usageTime(3599, 'en-US')).toBe('59m')
  expect(usageTime(38, 'en-US')).toBe('38s')
})
it.each([
  [{}, '/api/viewing-history/stats'],
  [{ server: true }, '/api/users/stats'],
  [{ userGuid: 'user-id' }, '/api/users/user-id/stats'],
])('selects the route for %j', async (scope, path) => {
  api.get.mockResolvedValue({ data: {} })
  await fetchStatistics({ ...scope, days: 90, library: 'games' })
  expect(api.get).toHaveBeenCalledWith(path, {
    params: { days: 90, library: 'games', timezone: expect.any(String) },
  })
})

it('changes period, renders measurements and keeps server-wide counts private', async () => {
  api.get
    .mockResolvedValueOnce({
      data: {
        plays: 1,
        measured_plays: 1,
        completed: 0,
        titles: 1,
        peak: 1,
        active_days: 1,
        seconds: 3600,
        activity: Array.from({ length: 7 }, () => Array(24).fill(0)),
        timeline: [day(0)],
        libraries: { shows: { plays: 1, seconds: 3600 } },
        popular: [{ guid: 'title', name: 'Test', plays: 1, seconds: 3600, library: 'shows' }],
        longest: [{ guid: 'title', name: 'Test', plays: 1, seconds: 3600, library: 'shows' }],
        delivery: [
          {
            connection: 'all',
            seconds: 3600,
            dimensions: { video_codec: [{ value: 'hevc', seconds: 3600 }] },
          },
          { connection: 'turn', seconds: 3600, dimensions: {} },
        ],
      },
    })
    .mockResolvedValueOnce({ data: { plays: 0 } })
  const wrapper = mount(PlaybackStatistics, {
    global: {
      stubs: { QSelect: true, QSkeleton: true, QIcon: true },
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
    },
  })
  await flushPromises()
  expect(wrapper.text()).toContain('HEVC')
  expect(wrapper.text()).toContain('TURN-Relay')
  expect(wrapper.text()).not.toContain('Aktivste Nutzer')
  await wrapper.get('.period button').trigger('click')
  await flushPromises()
  expect(api.get.mock.calls[1][1].params.days).toBe(7)
  expect(wrapper.text()).toContain(de.statistics.empty)
  expect(wrapper.text()).not.toContain('HEVC')
  wrapper.unmount()
})

it('preserves library counts and times when grouping a whole year', () => {
  const timeline = Array.from({ length: 365 }, (_, i) => ({
    ...day(i),
    libraries: { music: { plays: 1, seconds: 100 }, shows: { plays: 2, seconds: 3500 } },
  }))
  const groups = timelineGroups(timeline, 'en-US')
  expect(groups[0].libraries.music).toEqual({ plays: 31, seconds: 3100 })
  expect(groups[0].libraries.shows).toEqual({ plays: 62, seconds: 108500 })
  expect(groups.reduce((sum, d) => sum + d.libraries.music.plays, 0)).toBe(365)
  expect(timeline[0].libraries.music.plays).toBe(1)
})

it('stacks activity and technology by library, switches measure and filters from the legend', async () => {
  const grid = (n) =>
    Array.from({ length: 7 }, (_, i) => Array.from({ length: 24 }, (_, j) => (i + j === 0 ? n : 0)))
  const libraries = { music: { plays: 2, seconds: 60 }, movies: { plays: 1, seconds: 120 } }
  const total = { plays: 3, seconds: 180, libraries }
  const delivery = { seconds: 180, library_seconds: { music: 60, movies: 120 } }
  api.get.mockResolvedValue({
    data: {
      ...total,
      titles: 2,
      active_days: 1,
      completed: 1,
      peak: 2,
      measured_plays: 3,
      activity: grid(3),
      activity_by_library: { music: grid(2), movies: grid(1) },
      seconds_by_library: { music: grid(60), movies: grid(120) },
      timeline: [{ ...day(0), ...total }],
      popular: [{ guid: 'abc', name: 'Track', library: 'music', ...libraries.music }],
      longest: [{ guid: 'xyz', name: 'Movie', library: 'movies', ...libraries.movies }],
      delivery: [
        {
          connection: 'all',
          ...delivery,
          dimensions: { audio_codec: [{ value: 'aac', ...delivery }] },
        },
        { connection: 'direct', ...delivery, dimensions: {} },
      ],
    },
  })
  const wrapper = mount(PlaybackStatistics, {
    global: {
      stubs: { QSelect: true, QTooltip: true },
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
    },
  })
  await flushPromises()
  expect(wrapper.findAll('.legend button')).toHaveLength(7)
  expect(wrapper.findAll('.bars [data-library]')).toHaveLength(2)
  expect(wrapper.get('.switch button[aria-pressed=true]').text()).toContain('Aktive Zeit')
  expect(wrapper.get('.switch button[aria-pressed=true]').text()).toContain(usageTime(180, 'de-DE'))
  expect(wrapper.get('.bars [data-library="music"]').element.style.flexGrow).toBe('60')
  expect(wrapper.get('.heatmap [data-library="music"]').element.style.flexGrow).toBe('60')
  expect(wrapper.get('.heatmap').attributes('aria-valuetext')).toContain(usageTime(180, 'de-DE'))
  expect(wrapper.text()).toContain('Movie')
  expect(wrapper.get('.bars').attributes('aria-valuetext')).toContain('Musik')
  expect(wrapper.findAll('.heatmap [data-library]')).toHaveLength(2)
  expect(wrapper.findAll('.technology [data-library="music"]')).toHaveLength(2)
  await wrapper.findAll('.switch button')[1].trigger('click')
  expect(wrapper.get('.bars [data-library="music"]').element.style.flexGrow).toBe('2')
  expect(wrapper.text()).toContain('Track')
  expect(wrapper.get('.heatmap [data-library="music"]').element.style.flexGrow).toBe('2')
  expect(api.get).toHaveBeenCalledTimes(1)
  await wrapper
    .findAll('.legend button')
    .find((button) => button.text() === 'Musik')
    .trigger('click')
  await flushPromises()
  expect(api.get.mock.calls[1][1].params.library).toBe('music')
  wrapper.unmount()
})

it('distinguishes missing game measurements from zero time and restores the time view', async () => {
  const game = { title: 'Game', plays: 11, seconds: 0 }
  const grid = Array.from({ length: 7 }, () => Array(24).fill(0))
  const previous = {
    plays: 11,
    seconds: 0,
    titles: 1,
    active_days: 1,
    completed: 0,
    peak: 0,
    measured_plays: 0,
    activity: grid,
    activity_by_library: { games: grid },
    seconds_by_library: {},
    timeline: [{ ...day(0), ...game, libraries: { games: game } }],
    libraries: { games: game },
    popular: [],
    longest: [],
    delivery: [],
  }
  api.get.mockResolvedValueOnce({ data: previous }).mockResolvedValueOnce({
    data: {
      ...previous,
      measured_plays: 1,
      seconds: 120,
      libraries: { games: { ...game, seconds: 120 } },
    },
  })
  const wrapper = mount(PlaybackStatistics, {
    global: {
      stubs: { QSelect: true, QTooltip: true },
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
    },
  })
  await flushPromises()
  expect(wrapper.get('.switch button').attributes('disabled')).toBeDefined()
  expect(wrapper.get('.switch button').text()).toContain('—')
  expect(wrapper.get('.switch button[aria-pressed=true] strong').text()).toBe('11')
  expect(wrapper.find('.switch + .kpis').exists()).toBe(true)
  expect(wrapper.get('.trend .insight').text()).not.toContain(usageTime(0, 'de-DE'))
  await wrapper.get('.period button').trigger('click')
  await flushPromises()
  expect(wrapper.find('.switch + .kpis').exists()).toBe(true)
  expect(wrapper.get('.switch button:last-child strong').text()).toBe('11')
  expect(wrapper.get('.switch button[aria-pressed=true]').text()).toContain(usageTime(120, 'de-DE'))
  wrapper.unmount()
})
