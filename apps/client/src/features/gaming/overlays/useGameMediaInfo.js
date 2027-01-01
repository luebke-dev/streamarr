import { ref, computed, watch, shallowRef } from 'vue'
import { getMediaSummary } from 'src/features/library/mediaApi'
import { getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'
import { useI18n } from 'vue-i18n'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'
import { posterUrl } from 'src/shared/utils/posterUrls'

export function useGameMediaInfo({ episode, playback, music }) {
  const { t } = useI18n()
  const track = computed(() => music.value?.currentTrack)
  const album = shallowRef(null)
  watch(track, async (song, _, onCleanup) => {
    album.value = null
    const guid = song?.albumGuid || song?.parent_guid
    if (!guid || song.albumTitle || song.album_title) return
    let active = true
    onCleanup(() => {
      active = false
    })
    const info = await getMediaSummary(guid).catch(() => null)
    if (active && info?.media_type === 'ALBUMS') album.value = info
  })
  const videoCover = ref(null)
  const seriesGuid = ref(null)
  watch(episode, async (guid, _, onCleanup) => {
    videoCover.value = null
    seriesGuid.value = null
    const current = playback()
    if (!guid || !current) return
    const item = current.item
    const media = item.media_item
    const fallback = () => getMediaImageUrl(media, { preferBackdrop: false, fallback: null })
    if (item.movie_guid) {
      videoCover.value = posterUrl({ guid, media_type: 'MOVIES' }, fallback)
      return
    }
    let show = item.show_guid || media?.show_guid
    if (!show && media?.parent_guid) {
      let active = true
      onCleanup(() => {
        active = false
      })
      const parent = await getMediaSummary(media.parent_guid).catch(() => null)
      if (!active) return
      show = parent?.media_type === 'SHOWS' ? parent.guid : parent?.parent_guid
    }
    seriesGuid.value = show
    videoCover.value = posterUrl({ guid: show, media_type: 'SHOWS' }, fallback)
  })
  const cover = usePosterSource(() =>
    music.value
      ? track.value?.albumArt ||
        getMediaImageUrl(album.value, { preferBackdrop: false, fallback: null })
      : videoCover.value,
  )

  const nowPlaying = computed(() => {
    if (music.value) {
      if (music.value.error) return { title: t('playPage.gameVideoError') }
      const song = track.value
      const artist = song?.artist || song?.description || album.value?.description
      return {
        title: [artist, song?.title].filter(Boolean).join(' – ') || t('music'),
        detail: song?.albumTitle || song?.album_title || album.value?.title,
      }
    }
    const current = playback()
    if (!episode.value || !current) return {}
    const item = current.item
    const media = item.media_item
    if (item.movie_guid) return { title: media?.title }
    const season = item.season_number ?? media?.season_number
    const number = item.episode_number ?? media?.episode_number ?? media?.sequence_number
    const label = [season != null && 'S' + season, number != null && 'E' + number]
      .filter(Boolean)
      .join(' ')
    return {
      title: item.show_title || media?.title,
      detail: [label, item.show_title && media?.title].filter(Boolean).join(' · '),
    }
  })

  return { track, nowPlaying, cover, seriesGuid }
}
