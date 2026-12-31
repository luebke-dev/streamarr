<template>
  <div class="play-status" :class="{ 'is-prompt': prompt || $slots.default }">
    <img v-if="backdropUrl" class="scene" :src="backdropUrl" alt="" />
    <div class="shade" />

    <q-btn
      round
      flat
      icon="mdi-arrow-left"
      class="back"
      :aria-label="t('playPage.goBack')"
      @click="emit('back')"
    />

    <main class="panel" :class="{ 'has-title': title || loading }">
      <div v-if="title || loading" class="poster" aria-hidden="true">
        <PosterFallback :media="contentInfo" :type="contentType" />
        <img
          v-if="posterUrl && !brokenPoster"
          :src="posterUrl"
          alt=""
          @error="brokenPoster = true"
        />
      </div>
      <div class="copy">
        <template v-if="title || loading">
          <div v-if="typeLabel" class="eyebrow">
            <q-icon :name="typeIcon" size="1.25em" />
            {{ typeLabel }}
            <span v-if="episodeBadge">{{ episodeBadge }}</span>
          </div>
          <h1 v-if="title">{{ title }}</h1>
          <div v-else class="title-placeholder" aria-hidden="true" />
          <p v-if="subtitle" class="subtitle">{{ subtitle }}</p>
          <p v-if="description && !prompt" class="description">{{ description }}</p>
        </template>

        <slot v-if="$slots.default" />
        <section v-else-if="prompt" class="notice" role="alert">
          <div class="notice-heading">
            <q-icon
              :name="notice.icon"
              size="1.35em"
              :class="warning ? 'text-amber-5' : 'text-grey-4'"
            />
            <h2>{{ notice.heading }}</h2>
          </div>
          <p>{{ notice.body }}</p>
          <div class="actions">
            <q-btn
              unelevated
              rounded
              no-caps
              color="primary"
              :icon="warning ? (warning.download ? 'mdi-download' : 'mdi-play') : 'mdi-refresh'"
              :label="notice.action"
              @click="warning ? emit('accept-quality') : emit('retry')"
            />
            <q-btn flat rounded no-caps :label="t('playPage.goBack')" @click="emit('back')" />
          </div>
        </section>

        <section v-else class="transfer" :aria-label="step">
          <div class="line">
            <span class="step" role="status">
              <q-icon v-if="stepIcon" :name="stepIcon" size="1.35em" aria-hidden="true" />
              {{ step }}
            </span>
            <span v-if="measured" class="percent">{{ percent }}</span>
          </div>
          <q-linear-progress
            v-if="!denied"
            :value="measured ? downloadProgress / 100 : 0"
            :indeterminate="!measured && !paused"
            size="6px"
            rounded
            :color="paused ? 'grey-5' : 'primary'"
            :aria-label="step"
          />
          <div v-if="denied" class="foot">{{ t('playPage.checkIndexerAccess') }}</div>
          <div v-else-if="preparingRunner" class="foot">{{ t('playPage.preparingRunner') }}</div>
          <div v-else-if="automatic || speed" class="foot">
            <span v-if="automatic">{{
              t(type === 'game' ? 'playPage.automaticGameStart' : 'playPage.automaticStart')
            }}</span>
            <span v-if="speed" class="speed">{{ speed }}</span>
          </div>
        </section>
      </div>
    </main>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { downloadLabelKey, processingIcons } from 'src/features/downloads/downloadPhase'
import PosterFallback from 'src/features/library/artwork/PosterFallback.vue'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'
import { overlayServeUrl } from 'src/shared/utils/posterUrls'
import {
  formatSpeed,
  getTmdbBackdropUrl,
  getTmdbPosterUrl,
  getTmdbStillUrl,
} from 'src/shared/composables/useMediaFormatters'

const props = defineProps({
  loading: Boolean,
  preparingRunner: Boolean,
  status: { type: String, default: '' },
  contentInfo: Object,
  contentType: String,
  downloadProgress: { type: Number, default: null },
  downloadSpeed: Number,
  downloadPhase: String,
  qualityWarning: Object,
  errorMessage: String,
})
const emit = defineEmits(['back', 'retry', 'accept-quality'])
const { t, locale } = useI18n()
const item = computed(() => props.contentInfo || {})
const isEpisode = computed(
  () => props.contentType === 'episode' || item.value.media_type === 'EPISODES',
)
const typeIcons = {
  movie: 'mdi-movie-open-outline',
  episode: 'mdi-television',
  book: 'mdi-book-open-page-variant-outline',
  game: 'mdi-gamepad-variant-outline',
}
const type = computed(() => (isEpisode.value ? 'episode' : props.contentType))
const typeIcon = computed(() => typeIcons[type.value])
const typeLabel = computed(() => (typeIcon.value ? t('adminDownloads.types.' + type.value) : ''))
const title = computed(
  () => (isEpisode.value && item.value.show_title) || item.value.title || item.value.name || '',
)
const subtitle = computed(() =>
  isEpisode.value && item.value.title !== title.value ? item.value.title : '',
)
const description = computed(() => item.value.description || item.value.overview)
const episodeBadge = computed(() => {
  const { season_number: season, episode_number: episode } = item.value
  if (!isEpisode.value || episode == null) return ''
  const digits = (number) => String(number).padStart(2, '0')
  return (season == null ? '' : 'S' + digits(season)) + 'E' + digits(episode)
})

const backdropUrl = usePosterSource(() => {
  const c = item.value
  return (
    (c.backdrop_path && overlayServeUrl(c, 'BACKDROP')) ||
    getTmdbBackdropUrl(c.backdrop_path, 'w1280') ||
    (c.show_backdrop_path &&
      overlayServeUrl({ guid: c.show_guid, media_type: 'SHOWS' }, 'BACKDROP')) ||
    getTmdbBackdropUrl(c.show_backdrop_path, 'w1280') ||
    getTmdbStillUrl(c.still_path, 'w780')
  )
})

const posterUrl = usePosterSource(() => {
  const c = item.value
  return (
    (c.show_poster_path && overlayServeUrl({ guid: c.show_guid, media_type: 'SHOWS' })) ||
    getTmdbPosterUrl(c.show_poster_path, 'w500') ||
    ((c.poster_path || c.poster_url) && overlayServeUrl(c)) ||
    getTmdbPosterUrl(c.poster_path || c.poster_url, 'w500') ||
    getTmdbStillUrl(c.still_path, 'w500')
  )
})
const brokenPoster = ref(false)
watch(posterUrl, () => {
  brokenPoster.value = false
})

const warning = computed(() => props.status === 'confirm_quality' && props.qualityWarning)
const prompt = computed(
  () => !props.loading && (warning.value || ['error', 'no-release'].includes(props.status)),
)
const notice = computed(() => {
  if (warning.value)
    return {
      icon: 'mdi-alert-outline',
      heading: t(
        warning.value.kind === 'cam' ? 'playPage.camWarning' : 'common.lowQualityWarningTitle',
      ),
      body: t(
        warning.value.download
          ? 'playPage.qualityBeforeDownload'
          : 'playPage.qualityBeforePlayback',
      ),
      action: t(warning.value.download ? 'playPage.downloadAnyway' : 'common.playAnyway'),
    }
  const missing = props.status === 'no-release'
  return {
    icon: missing ? 'mdi-magnify-close' : 'mdi-alert-circle-outline',
    heading: t(missing ? 'playPage.noRelease' : 'playPage.error'),
    body: missing ? t('playPage.noReleaseDesc') : props.errorMessage,
    action: t('playPage.retry'),
  }
})

const phase = computed(() =>
  props.status === 'downloading' && !props.loading ? props.downloadPhase : '',
)
const denied = computed(() => phase.value === 'indexer_denied')
const paused = computed(() => phase.value === 'paused')
const transferring = computed(() =>
  ['downloading', 'transferring', 'in_progress', 'recovering'].includes(phase.value),
)
const measured = computed(
  () =>
    Number.isFinite(props.downloadProgress) &&
    (transferring.value || paused.value || Object.hasOwn(processingIcons, phase.value)),
)
const percent = computed(() =>
  new Intl.NumberFormat(locale.value, { style: 'percent', maximumFractionDigits: 1 }).format(
    props.downloadProgress / 100,
  ),
)
const speed = computed(() =>
  transferring.value && props.downloadSpeed > 0 ? formatSpeed(props.downloadSpeed) : '',
)
const automatic = computed(
  () =>
    Boolean(phase.value) &&
    !paused.value &&
    !props.preparingRunner &&
    !['probing', 'searching'].includes(phase.value) &&
    ['movie', 'episode', 'game'].includes(type.value),
)
const step = computed(() => {
  if (props.preparingRunner) return t('playPage.runnerSetup')
  if (props.loading && type.value === 'game') {
    if (props.status === 'connecting') return t('playPage.gameConnecting')
    if (props.status === 'waiting-for-frame') return t('playPage.gameFirstFrame')
    return t('playPage.launchingGame')
  }
  return t(downloadLabelKey(phase.value))
})
const stepIcon = computed(() => {
  if (props.preparingRunner) return 'mdi-package-down'
  if (props.loading && type.value === 'game') {
    if (props.status === 'connecting') return 'mdi-lan-connect'
    if (props.status === 'waiting-for-frame') return 'mdi-monitor-play'
    return 'mdi-gamepad-variant-outline'
  }
  if (denied.value) return 'mdi-lock-outline'
  if (paused.value) return 'mdi-pause-circle-outline'
  if (Object.hasOwn(processingIcons, phase.value)) return processingIcons[phase.value]
  if (transferring.value) return 'mdi-download'
  if (phase.value === 'searching') return 'mdi-magnify'
  if (phase.value === 'retrying_submission') return 'mdi-timer-sand'
  if (['queued', 'pending'].includes(phase.value)) return 'mdi-clock-outline'
  return 'mdi-play-circle-outline'
})
</script>

<style scoped>
.play-status {
  position: relative;
  isolation: isolate;
  display: grid;
  min-height: 100vh;
  min-height: 100dvh;
  color: #fff;
  background: radial-gradient(
    ellipse at 30% 20%,
    color-mix(in srgb, var(--q-primary) 24%, #10131d),
    #08090d 76%
  );
  overflow: hidden;
  padding: max(5rem, calc(env(safe-area-inset-top) + 4.5rem))
    max(6vw, env(safe-area-inset-right), env(safe-area-inset-left))
    max(3.5rem, env(safe-area-inset-bottom));
}
.scene,
.shade {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  z-index: -1;
}
.scene {
  object-fit: cover;
  object-position: 50% 32%;
}
.shade {
  background:
    linear-gradient(90deg, rgba(6, 9, 15, 0.36), rgba(7, 9, 13, 0.67) 56%, rgba(7, 9, 13, 0.74)),
    linear-gradient(
      0deg,
      #07080b 0%,
      rgba(7, 8, 11, 0.62) 52%,
      rgba(7, 8, 11, 0.22) 88%,
      rgba(7, 8, 11, 0.36)
    );
}
.back {
  position: absolute;
  top: calc(env(safe-area-inset-top) + clamp(1rem, 3vw, 2.25rem));
  left: calc(env(safe-area-inset-left) + clamp(1rem, 3vw, 2.25rem));
  background: #06090e80;
  width: 44px;
  height: 44px;
  z-index: 1;
}
.panel {
  width: min(32rem, 100%);
  place-self: center;
}
.panel.has-title {
  width: min(62rem, 100%);
  display: grid;
  align-items: center;
  grid-template-columns: clamp(11rem, min(24vw, 38vh), 18.75rem) minmax(0, 1fr);
  gap: clamp(2rem, 4.6vw, 4.5rem);
}
.poster {
  position: relative;
  aspect-ratio: 2/3;
  overflow: hidden;
  border-radius: 1rem;
  box-shadow:
    0 1.65rem 4rem #0009,
    0 0 0 1px #ffffff20;
}
.poster img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.copy {
  min-width: 0;
}
.eyebrow,
.step,
.notice-heading,
.line,
.actions,
.foot {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}
.eyebrow {
  text-transform: uppercase;
  color: #e4e6ed;
  letter-spacing: 0.14em;
  font-size: 0.8rem;
  font-weight: 600;
  margin-bottom: 0.85rem;
}
.eyebrow span {
  border-inline-start: 1px solid #ffffff50;
  padding-inline-start: 0.6rem;
  letter-spacing: 0.07em;
}
h1,
h2,
p {
  margin: 0;
  letter-spacing: normal;
}
h1 {
  font-size: clamp(1.95rem, 3.8vw, 3.6rem);
  font-weight: 750;
  letter-spacing: -0.032em;
  line-height: 1.07;
  text-wrap: balance;
  overflow-wrap: anywhere;
}
.title-placeholder {
  width: 74%;
  height: clamp(1.75rem, 3.8vw, 3rem);
  border-radius: 0.4rem;
  background: #ffffff19;
}
.subtitle {
  margin-top: 0.55rem;
  font-size: clamp(1rem, 2vw, 1.3rem);
  color: #f0f2f7;
}
.description {
  font-size: 1rem;
  margin-top: 1.1rem;
  color: #d5d8e1;
  line-height: 1.55;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
}
.has-title .transfer,
.notice {
  margin-top: clamp(1.8rem, 5vh, 3rem);
}
.transfer {
  font-size: 1.03rem;
  font-weight: 550;
  font-variant-numeric: tabular-nums;
}
.line,
.foot {
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.45rem;
}
.line {
  margin-bottom: 0.82rem;
}
.step .q-icon {
  color: color-mix(in srgb, var(--q-primary) 50%, #fff);
}
.percent {
  font-size: 1.18em;
  font-weight: 650;
}
.transfer :deep(.q-linear-progress__track) {
  opacity: 0.18;
  background: #fff;
}
.foot {
  margin-top: 0.75rem;
  font-size: 0.88rem;
  font-weight: 400;
  color: #c0c6d1;
}
.speed {
  margin-inline-start: auto;
  color: #f2f5fc;
  white-space: nowrap;
}
.notice {
  border-top: 1px solid #ffffff30;
  padding-top: 1.45rem;
}
.notice h2 {
  font-size: 1.22rem;
  line-height: 1.3;
  font-weight: 650;
}
.notice p {
  margin-top: 0.6rem;
  line-height: 1.5;
  color: #d9dce4;
  font-size: 1rem;
  overflow-wrap: anywhere;
  max-height: 28vh;
  overflow-y: auto;
}
.actions {
  margin-top: 1.45rem;
  flex-wrap: wrap;
}
.actions .q-btn {
  font-weight: 550;
  min-height: 44px;
  padding: 0 1.2rem;
}
.q-btn:focus-visible {
  outline: 3px solid white;
  outline-offset: 3px;
}

@media (max-width: 680px) and (orientation: portrait) {
  .play-status {
    padding: calc(env(safe-area-inset-top) + 4.5rem) 6.1vw calc(env(safe-area-inset-bottom) + 2rem);
  }
  .shade {
    background: linear-gradient(180deg, #05081155, #070910eb 53%, #070910 100%);
  }
  .panel.has-title {
    width: min(29rem, 100%);
    display: flex;
    flex-direction: column;
    gap: clamp(1.1rem, 3.8vh, 2.3rem);
  }
  .poster {
    width: clamp(7.5rem, min(45vw, 24vh), 13rem);
    border-radius: 0.85rem;
  }
  .copy {
    width: 100%;
    text-align: center;
  }
  .title-placeholder {
    margin-inline: auto;
  }
  .eyebrow,
  .actions,
  .notice-heading {
    justify-content: center;
  }
  h1 {
    font-size: clamp(1.65rem, 6.6vw, 2.25rem);
    line-height: 1.12;
  }
  .description {
    display: none;
  }
  .eyebrow {
    font-size: 0.72rem;
    margin-bottom: 0.6rem;
  }
  .transfer {
    text-align: start;
    font-size: 0.95rem;
  }
  .foot {
    font-size: 0.81rem;
  }
  .notice {
    margin-top: 1.55rem;
    padding-top: 1.15rem;
  }
  .notice h2 {
    font-size: 1.06rem;
  }
  .notice p {
    font-size: 0.94rem;
  }
  .actions {
    margin-top: 1rem;
  }
  .is-prompt .poster {
    width: min(35vw, 19vh);
  }
}
@media (max-height: 630px) and (orientation: portrait) {
  .panel.has-title {
    gap: 1rem;
  }
  .eyebrow {
    display: none;
  }
  .is-prompt .poster {
    width: min(32vw, 16vh);
  }
  .notice {
    margin-top: 1rem;
    padding-top: 1rem;
  }
}
@media (max-height: 560px) and (orientation: landscape) {
  .play-status {
    padding: 1.55rem max(5vw, env(safe-area-inset-right)) 1.55rem
      max(11vw, calc(env(safe-area-inset-left) + 4.25rem));
  }
  .panel.has-title {
    grid-template-columns: min(21vw, 42vh) minmax(0, 1fr);
    gap: 4vw;
  }
  .back {
    left: calc(0.75rem + env(safe-area-inset-left));
    top: calc(0.75rem + env(safe-area-inset-top));
  }
  .description,
  .eyebrow {
    display: none;
  }
  h1 {
    font-size: clamp(1.35rem, 3.5vw, 2.1rem);
  }
  .has-title .transfer,
  .notice {
    margin-top: 1rem;
  }
  .notice {
    padding-top: 0.7rem;
  }
  .notice p {
    font-size: 0.92rem;
    margin-top: 0.3rem;
  }
  .actions {
    margin-top: 0.8rem;
  }
}
.mini-video .play-status {
  min-height: 0;
  height: 100%;
  padding: 1.25rem;
  overflow: auto;
}
.mini-video .panel.has-title {
  display: block;
}
.mini-video .play-status :is(.description, .eyebrow, .poster, .back, .subtitle, .foot) {
  display: none;
}
.mini-video h1 {
  font-size: 1.12rem;
  padding-inline-end: 1.7rem;
}
.mini-video .notice {
  margin-top: 0;
  border: none;
  padding: 0;
}
.mini-video .is-prompt h1 {
  display: none;
}
.mini-video .notice-heading {
  justify-content: start;
  padding-inline-end: 1.5rem;
  text-align: start;
}
.mini-video .notice h2 {
  font-size: 1rem;
}
.mini-video .notice p {
  font-size: 0.88rem;
  text-align: start;
}
.mini-video .actions {
  margin-top: 0.75rem;
  gap: 0.3rem;
}
.mini-video .actions .q-btn {
  padding: 0 0.7rem;
}
@media (prefers-reduced-motion: reduce) {
  .transfer :deep(.q-linear-progress__model) {
    animation: none;
    transition: none;
  }
}
</style>
