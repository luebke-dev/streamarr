import { api } from 'src/shared/api/client'
import { MAX_REMOTE_TRACKS, playerTrack } from './musicTracks'

function localTracks(rows) {
  return rows.map((row) => ({ ...playerTrack(row), localOnly: true }))
}

export async function fetchMix(mode, { seed, exclude, signal } = {}) {
  const { data } = await api.post(
    '/api/music/mixes',
    {
      mode,
      ...(seed && { seed }),
      ...(exclude?.length && { exclude: exclude.slice(-MAX_REMOTE_TRACKS) }),
    },
    { signal },
  )
  return {
    source: data.source,
    items: data.tracks,
    tracks: localTracks(data.tracks),
    options: { local_only: true, ...(data.radio_seed && { radio_seed: data.radio_seed }) },
  }
}

export async function savedMusicQueue(guid) {
  try {
    const { data } = await api.get('/api/music/queue/' + guid, { timeout: 3500 })
    if (!data || data.tracks?.[data.index]?.guid !== guid) return null
    const { tracks, index, ...options } = data
    return { tracks: localTracks(tracks), index, options: { ...options, local_only: true } }
  } catch {
    // An expired session snapshot should never block ordinary album playback.
    return null
  }
}
