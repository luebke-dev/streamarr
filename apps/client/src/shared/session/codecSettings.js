import { api } from 'src/shared/api/client'
import { fileCodecs } from 'src/platform/capabilities'
import { logger } from 'src/shared/utils/logger'

const endpoint = '/api/users/me/codec-settings'

// Release scoring belongs to the account, while playback is negotiated per
// device. Don't overwrite a saved profile when a decoder cannot be probed.
export async function syncCodecSettings(current) {
  try {
    const { video_codecs, audio_codecs } = await fileCodecs()
    if (!current() || !video_codecs.length) return
    const { data } = await api.get(endpoint)
    if (!current()) return
    const same = (saved, detected) =>
      saved?.length === detected.length && detected.every((codec) => saved.includes(codec))
    if (
      same(data.supported_video_codecs, video_codecs) &&
      same(data.supported_audio_codecs, audio_codecs)
    )
      return
    await api.put(endpoint, {
      supported_video_codecs: video_codecs,
      supported_audio_codecs: audio_codecs,
      codec_match_bonus: data.codec_match_bonus ?? 5,
      codec_mismatch_penalty: data.codec_mismatch_penalty ?? 10,
    })
  } catch (error) {
    logger.warn('Failed to sync codec settings:', error)
  }
}
