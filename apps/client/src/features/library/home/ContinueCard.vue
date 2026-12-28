<template>
  <PosterFrame
    class="continue-watching-card"
    :class="{ 'live-frame': active, paired, leading }"
    role="group"
    :aria-label="label"
    :data-continue-id="item.guid"
    :title="title"
    :media="detailMedia"
    :badge-media="badgeMedia"
    :image-url="artwork"
    continue-card
    flat
    @details="details"
    v-slot="{ badges }"
  >
    <button
      type="button"
      class="preview q--avoid-card-border"
      :data-couch-item="item.guid"
      :aria-label="playLabel"
      data-tv-play
      @tv-play.stop="play"
      @click="play"
    >
      <!-- A loading QImg replaces its slot. Keep the stream mounted when the snapshot changes. -->
      <span class="preview-artwork rounded-borders" :style="{ aspectRatio: aspect }">
        <PosterArtwork
          :media="badgeMedia"
          :src="
            item.live?.preview &&
            item.live?.preview_views?.card !== 'off' &&
            badges?.live_preview !== false
              ? 'data:image/jpeg;base64,' + item.live.preview
              : artwork
          "
          alt=""
          :ratio="aspect"
          class="fit"
          no-spinner
          no-transition
        />
        <LiveGamePreview
          v-if="
            item.live?.preview_ticket &&
            item.live?.preview_views?.card !== 'off' &&
            badges?.live_preview !== false
          "
          :key="item.live.session_id"
          :still="item.live.preview_views?.card === 'still'"
          :session-id="item.live.session_id"
          :ticket="item.live.preview_ticket"
        />
        <LiveMediaPreview
          v-else-if="scene && badges?.live_preview"
          :key="scene.key"
          :path="scenePreviewPath(scene, badges.scene_preview)"
        />
      </span>
      <PosterBadges :badges="cardBadges(badges)" inset />
      <q-icon
        :name="active && !parked ? 'mdi-monitor-cellphone' : 'mdi-play-circle'"
        size="44px"
        class="play-icon"
        aria-hidden="true"
      />
      <q-icon v-if="leading" class="session-link" name="mdi-link-variant" aria-hidden="true" />
    </button>
    <PosterCaption
      class="cursor-pointer"
      :data-couch-item="'details-' + item.guid"
      role="link"
      tabindex="0"
      :aria-label="$t('common.posterDetails') + ' · ' + title"
      :item="badges?.show_year ? caption : { title }"
      :credit="credit"
      @click="details"
      @keydown.enter.prevent="details"
    />
    <div v-if="item.live && !canJoinGame(item.live)" class="text-caption">
      {{ $t('viewingHistory.twoDevices') }}
    </div>
  </PosterFrame>
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getArtworkImageUrl, getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'
import { useViewingHistory, historyMediaId } from 'src/features/playback/progress/useViewingHistory'
import { canJoinGame, isParkedGame } from 'src/features/gaming/sessions/gameSessions'
import { musicTags } from 'src/features/music/musicTracks'
import LiveGamePreview from 'src/features/gaming/sessions/LiveGamePreview.vue'
import PosterFrame from '../artwork/PosterFrame.vue'
import PosterBadges from '../artwork/PosterBadges.vue'
import PosterCaption from '../artwork/PosterCaption.vue'
import PosterArtwork from '../artwork/PosterArtwork.vue'
import LiveMediaPreview from './LiveMediaPreview.vue'
import { scenePreviewPath } from 'src/features/remote-control/playbackScene'

const props = defineProps({
  item: { type: Object, required: true },
  scene: Object,
  music: Boolean,
  active: Boolean,
  paired: Boolean,
  leading: Boolean,
})
const emit = defineEmits(['play'])
const { t } = useI18n()
const router = useRouter()
const { getPosterUrl, getTitle } = useViewingHistory()
const aspect = computed(() => (!props.paired && props.music ? 1 : 16 / 9))
const parked = computed(() => isParkedGame(props.item.live))
const historyTitle = computed(() => getTitle(props.item))
const title = computed(() => props.item.music_context?.title || historyTitle.value)
const label = computed(() =>
  props.active
    ? title.value + ' · ' + t(parked.value ? 'common.parked' : 'viewingHistory.liveGame')
    : title.value,
)
const playLabel = computed(() =>
  props.active && !parked.value
    ? label.value
    : t('common.play') + ' · ' + (historyTitle.value || title.value),
)
const caption = computed(() => {
  const { media_item: media, music_context: context } = props.item
  return {
    title: title.value,
    release_date: context?.release_date || media?.release_date,
    first_air_date: media?.first_air_date,
    year: media?.year,
  }
})
const credit = computed(() => {
  const item = props.item
  if (!item.music_context) return
  if (item.music_context.media_type === 'ARTISTS') return historyTitle.value
  const tags = musicTags(item.media_item)
  return tags.album_artist || tags.artist || item.media_item?.description || historyTitle.value
})
const badgeMedia = computed(() => {
  const item = props.item
  return (
    item.music_context || {
      ...item.media_item,
      guid: historyMediaId(item),
      media_type: item.media_item?.media_type || item.content_type,
    }
  )
})
// A grouped card represents its series, album or artist. Only playback uses
// the precise episode or track. Never favorite the history row or session ID.
const detailMedia = computed(() => {
  const item = props.item
  const parent = item.media_item?.parent_guid
  if (item.content_type === 'episode' && (item.show_guid || parent))
    return { guid: item.show_guid || parent, title: item.show_title, media_type: 'SHOWS' }
  if (props.music && !item.music_context && parent) return { guid: parent, media_type: 'ALBUMS' }
  return badgeMedia.value
})
const artwork = computed(() => {
  const item = props.item
  if (item.live?.artwork) return getArtworkImageUrl(item.live.artwork, { size: 'w500' })
  const media = item.media_item
  if (props.music) {
    const cover = item.music_context?.poster_path || media?.poster_path
    if (cover) return getArtworkImageUrl(cover, { size: 'w300' })
  }
  if (media?.backdrop_path) return getMediaImageUrl(media)
  if (item.content_type === 'episode' && media?.poster_path)
    return getArtworkImageUrl(media.poster_path, { size: 'w500' })
  return getPosterUrl(item, { fallback: null })
})

function cardBadges(badges) {
  const progress = props.item.progress_percentage
  if (props.item.live && badges) return { ...badges, game: props.item.live }
  return badges?.show_progress && progress > 0 && progress < 100 ? { ...badges, progress } : badges
}
function details() {
  const id = detailMedia.value.guid
  if (id) return router.push('/media/' + encodeURIComponent(id))
}
function play() {
  emit('play', title.value)
}
</script>

<style scoped>
.leading > .preview::after,
.live-frame:not(.paired) > .preview::after {
  content: '';
  position: absolute;
  inset: 0;
  z-index: 1;
  pointer-events: none;
  padding: 3px;
  border-radius: 8px;
  background: linear-gradient(115deg, #18edce, #38a7ff 28%, #a777ff 55%, #ff59ad 78%, #ffab58);
  -webkit-mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  mask-composite: exclude;
}

@media (prefers-reduced-motion: no-preference) {
  .leading > .preview::after,
  .live-frame:not(.paired) > .preview::after {
    animation:
      live-frame 1.6s ease-in-out infinite alternate,
      live-colors 9s linear infinite;
  }
}

@keyframes live-frame {
  from {
    opacity: 0.55;
  }
  to {
    opacity: 1;
  }
}

@keyframes live-colors {
  from {
    filter: hue-rotate(0deg);
  }
  to {
    filter: hue-rotate(360deg);
  }
}

.preview {
  position: relative;
  display: block;
  width: 100%;
  padding: 0;
  border: none;
  cursor: pointer;
  background: transparent;
  color: inherit;
  text-align: left;
  border-radius: 8px;
}

.preview-artwork {
  position: relative;
  display: block;
  width: 100%;
  overflow: hidden;
  border-radius: inherit;
  background: linear-gradient(120deg, #30363d, #171a1f);
}

.continue-watching-card {
  transition: transform 0.2s ease;
  border-radius: 8px;
  min-width: 0;
  background: transparent;
  position: relative;
}

.leading .preview {
  border-radius: 8px 0 0 8px;
}

.paired:not(.leading) .preview {
  border-radius: 0 8px 8px 0;
}

.leading .preview::after {
  width: calc(200% + 2px);
}

.paired .rounded-borders {
  min-height: var(--preview-height);
}

.session-link {
  position: absolute;
  top: 50%;
  left: calc(100% + 1px);
  transform: translate(-50%, -50%);
  z-index: 2;
  pointer-events: none;
  color: white;
  font-size: 17px;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 1px solid #ffffff50;
  background: #101520;
  box-shadow: 0 2px 6px #0008;
}

.continue-watching-card:not(.paired):hover {
  transform: scale(1.025);
}

.preview:focus-visible,
.poster-caption:focus-visible {
  outline: 2px solid currentColor;
  outline-offset: 2px;
}
.poster-caption:hover :deep(strong),
.poster-caption:focus-visible :deep(strong) {
  text-decoration: underline;
}
.play-icon {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  color: white;
  pointer-events: none;
  filter: drop-shadow(0 2px 8px rgba(0, 0, 0, 0.7));
  opacity: 0;
  transition: opacity 0.2s ease;
}
.preview:is(:focus-visible, [data-tv-focus]) .play-icon {
  opacity: 1;
}
@media (hover: hover) {
  .preview:hover .play-icon {
    opacity: 1;
  }
}
</style>
