import { it, expect, vi } from 'vitest'
import { api } from 'src/shared/api/client'
import {
  getPlaylistUrl,
  getDirectFileUrl,
  getAudioFileUrl,
  startPlayback,
  seekPlayback,
} from 'src/features/playback/usePlay'

it('resolves HLS, direct files and music against the live route even after launch', async () => {
  const { linkRoute, setServerUrl, SERVER_URL_KEY } = await import('src/platform/authStorage')
  const local = 'https://home.test/'
  const remote = 'https://remote.test'
  try {
    setServerUrl(local)
    expect(getPlaylistUrl('session', 'a+b')).toBe(
      'https://home.test/api/stream/session/playlist.m3u8?token=a%2Bb',
    )
    linkRoute.value = { local, remote }
    expect(getPlaylistUrl('session', 'a+b')).toBe(
      remote + '/api/stream/session/playlist.m3u8?token=a%2Bb',
    )
    expect(getDirectFileUrl('a+b')).toBe(remote + '/api/stream/file?token=a%2Bb')
    expect(getAudioFileUrl('a+b')).toBe(remote + '/api/stream/audio/file?token=a%2Bb')
    linkRoute.value = null
    expect(getDirectFileUrl('a+b')).toBe('https://home.test/api/stream/file?token=a%2Bb')
  } finally {
    linkRoute.value = null
    localStorage.removeItem(SERVER_URL_KEY)
  }
})

it('sends only an explicitly accepted source to the play endpoint', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { status: 'downloading' } })
  try {
    await startPlayback('movie', { confirmed_quality: 'chosen', media_source_id: 'file' })
    expect(post).toHaveBeenLastCalledWith('/api/play/movie', null, {
      params: expect.objectContaining({ confirmed_quality: 'chosen', media_source_id: 'file' }),
    })
    await startPlayback('movie')
    expect(post.mock.lastCall[2].params).not.toHaveProperty('confirmed_quality')
    expect(post.mock.lastCall[2].params.direct_audio_tracks).toBe(false)
    await startPlayback('movie', { direct_audio_tracks: true, audio_track: 0 })
    expect(post.mock.lastCall[2].params).toMatchObject({
      direct_audio_tracks: true,
      audio_track: 0,
    })
  } finally {
    post.mockRestore()
  }
})

it('budgets local starts and seeks without raising explicit limits or restricting a remote target', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { status: 'ready' } })
  const { getServerUrl } = await import('src/platform/authStorage')
  const root = getServerUrl(window.location.origin).replace(/\/+$/, '')
  const sample = {
    name: root + '/api/stream/session/seg.ts',
    transferSize: 1_000_300,
    encodedBodySize: 1_000_000,
    responseStart: 10,
    responseEnd: 1010,
  }
  const clock = vi.spyOn(performance, 'now').mockReturnValue(2000)
  const metrics = vi
    .spyOn(performance, 'getEntriesByType')
    .mockReturnValue([sample, sample, sample])
  const limits = () => post.mock.lastCall[2].params.client_max_bitrate
  try {
    await startPlayback('movie')
    expect(limits()).toBe(6_400_000)
    await startPlayback('movie', { max_bitrate: 4000 })
    expect(limits()).toBe(4_000_000)
    await seekPlayback('movie', 13, null, { client_max_bitrate: 8_000_000 })
    expect(limits()).toBe(6_400_000)
    await startPlayback('movie', { device_guid: 'other' })
    expect(limits()).toBeUndefined()
    await seekPlayback('movie', 13, null, { profile_id: 'renderer' })
    expect(limits()).toBeUndefined()
  } finally {
    metrics.mockRestore()
    clock.mockRestore()
    post.mockRestore()
  }
})
