import { ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useNativePlaybackExtras } from 'src/features/playback/native/useNativePlaybackExtras'

vi.mock('src/platform/authStorage', () => ({ getServerUrl: () => 'https://test/' }))
vi.mock('src/platform/runtime', () => ({ isDesktopApp: () => false }))

function player() {
  const props = {
    trickplayManifest: ref(null),
    previewSession: ref(null),
    cancelAdvance: ref(false),
    nextEpisode: ref(null),
    contentType: ref('episode'),
  }
  return { ...props, ...useNativePlaybackExtras(props) }
}

describe('shared native episode controls', () => {
  it('updates the next title as neighbours arrive, independently of manual navigation', () => {
    const { nextEpisode, nextUp, cancelAdvance, contentType } = player()
    expect(nextUp.value).toBeNull()
    nextEpisode.value = { guid: 'second', title: 'Follow-up' }
    expect(nextUp.value.nextTitle).toBe('Follow-up')
    cancelAdvance.value = true
    expect(nextUp.value).toBeNull()
    expect(nextEpisode.value.guid).toBe('second')
    cancelAdvance.value = false
    contentType.value = 'movie'
    expect(nextUp.value).toBeNull()
  })

  it('uses the current session’s absolute thumbnail URLs on Android', () => {
    const { nativeSprites, previewSession, trickplayManifest } = player()
    const url = '/api/stream/item/trickplay/preview.webp?token=test'
    trickplayManifest.value = { ready: true, session_id: 'item', sprites: [{ url }] }
    expect(nativeSprites.value).toBeNull()
    previewSession.value = 'item'
    expect(nativeSprites.value).toMatchObject({
      viaShell: false,
      sprites: [{ url: 'https://test' + url }],
    })
    previewSession.value = 'next'
    expect(nativeSprites.value).toBeNull()
  })
})
