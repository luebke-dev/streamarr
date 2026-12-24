import { describe, it, expect, vi, beforeEach } from 'vitest'
import { api } from 'src/shared/api/client'
import { fileCodecs } from 'src/platform/capabilities'
import { syncCodecSettings } from '../codecSettings'

vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn(), put: vi.fn() } }))
vi.mock('src/platform/capabilities', () => ({ fileCodecs: vi.fn() }))

const detected = { video_codecs: ['av1', 'h264'], audio_codecs: ['aac'] }
const current = () => true

describe('codec scoring settings', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    fileCodecs.mockResolvedValue(detected)
  })

  it('keeps deliberately disabled bonus and penalty when supported formats change', async () => {
    api.get.mockResolvedValue({ data: { codec_match_bonus: 0, codec_mismatch_penalty: 0 } })
    await syncCodecSettings(current)
    expect(api.put).toHaveBeenCalledWith('/api/users/me/codec-settings', {
      supported_video_codecs: detected.video_codecs,
      supported_audio_codecs: detected.audio_codecs,
      codec_match_bonus: 0,
      codec_mismatch_penalty: 0,
    })
  })

  it('avoids rewriting the same settings even if codec order differs', async () => {
    api.get.mockResolvedValue({
      data: { supported_video_codecs: ['h264', 'av1'], supported_audio_codecs: ['aac'] },
    })
    await syncCodecSettings(current)
    expect(api.put).not.toHaveBeenCalled()
  })

  it('does not contact the server on an unavailable decoder', async () => {
    fileCodecs.mockResolvedValue({ video_codecs: [], audio_codecs: [] })
    await syncCodecSettings(current)
    expect(api.get).not.toHaveBeenCalled()
    expect(api.put).not.toHaveBeenCalled()
  })

  it('cancels the update if the account changed during the request', async () => {
    api.get.mockResolvedValue({ data: {} })
    await syncCodecSettings(vi.fn().mockReturnValueOnce(true).mockReturnValue(false))
    expect(api.get).toHaveBeenCalledOnce()
    expect(api.put).not.toHaveBeenCalled()
  })
})
