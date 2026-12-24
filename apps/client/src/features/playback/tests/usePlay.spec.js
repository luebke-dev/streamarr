import { it, expect } from 'vitest'
import { getPlaylistUrl, getDirectFileUrl, getAudioFileUrl } from 'src/features/playback/usePlay'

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
