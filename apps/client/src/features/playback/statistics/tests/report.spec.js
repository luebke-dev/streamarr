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
