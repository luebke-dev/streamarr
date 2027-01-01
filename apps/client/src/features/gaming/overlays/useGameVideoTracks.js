import { ref, shallowRef, computed, watch, onScopeDispose } from 'vue'
import { useI18n } from 'vue-i18n'

function language(code) {
  if (!code || code.length > 35) return
  try {
    return new Intl.Locale(code.replaceAll('_', '-')).language
  } catch {
    return undefined
  }
}
function trackContext(data) {
  if (!data) return {}
  return {
    audio_language: language(data.audio?.find((row) => row.id === data.selectedAudio)?.language),
    subtitle_language: language(
      data.subtitles?.find((row) => row.id === data.selectedSubtitle)?.language,
    ),
    subtitles_off: data.selectedSubtitle === null,
  }
}

// Native IDs belong to one open file. Hand off languages instead.
export function useGameVideoTracks({ player, episode, waiting, playback, browser, onChange }) {
  const { t } = useI18n()
  let generation = 0
  let selection = 0
  const optionsOpen = ref(false)
  const tracks = shallowRef(null)
  const trackError = ref(false)
  const trackGroups = computed(() => {
    const data = tracks.value
    if (!data) return []
    return [
      {
        key: 'audio',
        label: 'audioTrack',
        selected: data.selectedAudio,
        options: data.audio || [],
      },
      {
        key: 'subtitles',
        label: 'subtitleTrack',
        selected: data.selectedSubtitle ?? null,
        options: [
          { id: null, label: t('playPage.nativePlayback.subtitlesOff') },
          ...(data.subtitles || []),
        ],
      },
    ]
  })

  function resetTracks() {
    generation++
    selection++
    optionsOpen.value = false
    tracks.value = null
    trackError.value = false
  }
  onScopeDispose(resetTracks)
  async function openOptions() {
    optionsOpen.value = true
    trackError.value = false
    if (browser) return
    const id = selection
    const data = await player.fetchTracks()
    if (id === selection) tracks.value = data
  }

  async function chooseTrack(kind, id) {
    const request = ++selection
    try {
      if (kind === 'audio') await player.selectAudioTrack(id)
      else await player.selectSubtitleTrack(id)
      if (request !== selection) return
      const updated = await player.fetchTracks()
      if (request !== selection) return
      tracks.value = updated
      trackError.value = false
      onChange()
    } catch {
      if (request === selection) trackError.value = true
    }
  }

  watch([episode, waiting], async ([guid, loading]) => {
    const current = playback()
    if (!guid || loading || browser || current?.guid !== guid) return
    const request = selection
    const data = await player.fetchTracks()
    if (!data || request !== selection) return
    tracks.value = data
    const desired = current.item.handoff
    if (!desired) return
    delete current.item.handoff
    const id = generation
    for (const kind of ['audio', 'subtitles']) {
      if (id !== generation) return
      const off = kind === 'subtitles' && desired.subtitles_off
      const code = language(kind === 'audio' ? desired.audio_language : desired.subtitle_language)
      const choice = code && data[kind]?.find((row) => language(row.language) === code)
      const selected = kind === 'audio' ? data.selectedAudio : data.selectedSubtitle
      if (off && selected != null) await chooseTrack(kind, null)
      else if (!off && choice && selected !== choice.id) await chooseTrack(kind, choice.id)
    }
  })

  return {
    optionsOpen,
    trackError,
    trackGroups,
    openOptions,
    chooseTrack,
    resetTracks,
    trackContext: () => trackContext(tracks.value),
  }
}
