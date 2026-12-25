<template>
  <q-page class="history-page">
    <div class="history">
      <div class="history-tools">
        <nav class="tabs" :aria-label="t('viewingHistory.col.progress')">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            :aria-pressed="status === tab.key"
            @click="status = tab.key"
          >
            {{ t('viewingHistory.' + tab.label) }}
          </button>
          <span v-if="items.length || (!loading && !error)" class="count">{{
            t('viewingHistory.entries', total)
          }}</span>
        </nav>
        <q-btn
          flat
          no-caps
          class="media-filter"
          icon-right="mdi-chevron-down"
          :icon="selected.icon"
          :label="selected.label"
          :aria-label="t('viewingHistory.mediaFilter') + ' · ' + selected.label"
        >
          <q-menu dark auto-close :offset="[0, 6]" class="rounded-borders">
            <q-list dark padding style="min-width: 205px">
              <q-item
                v-for="choice in choices"
                :key="choice.value"
                clickable
                :active="kind === choice.value"
                active-class="text-light-blue-3"
                @click="kind = choice.value"
              >
                <q-item-section avatar><q-icon :name="choice.icon" size="21px" /></q-item-section>
                <q-item-section>{{ choice.label }}</q-item-section>
                <q-item-section v-if="kind === choice.value" side
                  ><q-icon name="mdi-check" color="primary"
                /></q-item-section>
              </q-item>
            </q-list>
          </q-menu>
        </q-btn>
      </div>

      <section v-if="loading && !items.length" aria-busy="true" class="loading">
        <q-skeleton dark width="90px" height="21px" />
        <div v-for="n in 4" :key="n" class="skeleton">
          <q-skeleton dark class="artwork" />
          <div class="col">
            <q-skeleton dark type="text" width="56%" /><q-skeleton dark type="text" width="36%" />
          </div>
        </div>
      </section>
      <section v-else-if="!items.length && !error" class="notice">
        <q-icon name="mdi-history" size="42px" />
        <p>{{ t(filtered ? 'viewingHistory.noMatches' : 'viewingHistory.empty') }}</p>
        <q-btn v-if="filtered" no-caps flat :label="t('common.reset')" @click="reset" />
      </section>

      <section v-for="group in groups" :key="group.id" class="day">
        <h2>{{ group.label }}</h2>
        <ul>
          <li v-for="entry in group.entries" :key="entry.row.guid">
            <button
              type="button"
              class="watch"
              :data-couch-item="entry.row.guid"
              :aria-label="
                [entry.action, entry.accessibleTitle, entry.run, entry.gameTime]
                  .filter(Boolean)
                  .join(' · ')
              "
              @click="navigateToPlay(entry.row)"
              data-tv-play
              @tv-play.stop="navigateToPlay(entry.row)"
            >
              <span class="artwork" :class="{ square: entry.type === 'music' }">
                <ArtworkImage v-if="entry.art" :src="entry.art" alt="" no-spinner>
                  <template #error
                    ><q-icon class="absolute-center" :name="entry.icon" size="28px"
                  /></template>
                </ArtworkImage>
                <q-icon v-else :name="entry.icon" size="28px" />
                <span class="play-icon"
                  ><q-icon :name="entry.row.is_completed ? 'mdi-replay' : 'mdi-play'" size="21px"
                /></span>
              </span>
              <span class="copy">
                <span class="title">{{ entry.title }}</span>
                <span v-if="entry.subtitle" class="secondary">{{ entry.subtitle }}</span>
                <span class="meta"
                  ><time :datetime="entry.row.last_watched_at">{{ entry.time }}</time>
                  <span v-if="entry.run" class="play-number">{{ entry.run }}</span>
                  <span v-if="entry.gameTime" class="game-time">
                    <q-icon name="mdi-timer-outline" size="15px" aria-hidden="true" />
                    {{ entry.gameTime }}
                  </span>
                  <span v-else-if="entry.completed" class="completed"
                    ><q-icon name="mdi-check" size="15px" />{{
                      t('viewingHistory.completed')
                    }}</span
                  >
                  <span v-else-if="entry.progress">{{ entry.label }}</span>
                </span>
                <q-linear-progress
                  v-if="entry.progress && !entry.completed"
                  :value="entry.progress / 100"
                  :aria-label="t('common.posterProgress')"
                  rounded
                  size="4px"
                  track-color="grey-8"
                  class="progress"
                />
              </span>
              <span class="action">{{ entry.action }}</span>
            </button>
            <q-btn
              flat
              round
              class="remove"
              icon="mdi-delete-outline"
              :disable="loading"
              :aria-label="t('viewingHistory.delete') + ' · ' + entry.accessibleTitle"
              @click="target = entry"
            >
              <q-tooltip>{{ t('viewingHistory.delete') }}</q-tooltip>
            </q-btn>
          </li>
        </ul>
      </section>
      <div v-if="error" class="notice" role="alert">
        <p>{{ t('viewingHistory.loadError') }}</p>
        <q-btn flat no-caps icon="mdi-refresh" :label="t('viewingHistory.retry')" @click="load()" />
      </div>
      <div
        v-else-if="loading && items.length"
        class="more"
        role="status"
        :aria-label="t('common.loading')"
      >
        <q-spinner-dots size="28px" aria-hidden="true" />
      </div>
      <PageEndTrigger v-else-if="items.length && nextPage && !target" @load="loadMore" />
    </div>
    <q-dialog :model-value="!!target" :persistent="deleting" @hide="target = null">
      <q-card dark class="delete-dialog">
        <q-card-section>
          <h2>{{ t('viewingHistory.deleteConfirmTitle') }}</h2>
          <strong>{{ target?.accessibleTitle }}</strong>
          <p>{{ t('viewingHistory.deleteConfirmText') }}</p>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps :label="t('common.cancel')" :disable="deleting" v-close-popup />
          <q-btn
            flat
            no-caps
            color="negative"
            :label="t('viewingHistory.delete')"
            :loading="deleting"
            @click="forget"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup>
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { useViewingHistory } from 'src/features/playback/progress/useViewingHistory'
import {
  formatTime,
  formatEpisodeTitle,
  playbackTypeFor,
} from 'src/shared/composables/useMediaFormatters'
import { getViewingHistory } from 'src/features/playback/progress/historyApi'

const { t, locale } = useI18n()
const $q = useQuasar()
const { getPosterUrl, getTitle, navigateToPlay, removeItem } = useViewingHistory()
const items = ref([])
const total = ref(0)
const kind = ref('')
const status = ref('')
const loading = ref(false)
const error = ref(false)
const target = ref(null)
const deleting = ref(false)
const pageSize = 20
const nextPage = ref(1)
let request

function loadMore() {
  if (!loading.value && !error.value && !target.value) void load()
}

const tabs = [
  { key: '', label: 'filter.all' },
  { key: 'in_progress', label: 'filter.inProgress' },
  { key: 'completed', label: 'completed' },
]
const choices = computed(() => [
  { value: '', icon: 'mdi-filter-variant', label: t('viewingHistory.allMedia') },
  { value: 'movie', icon: 'mdi-movie-open-outline', label: t('movies') },
  { value: 'episode', icon: 'mdi-television-play', label: t('shows') },
  { value: 'game', icon: 'mdi-controller', label: t('games') },
  { value: 'music', icon: 'mdi-music-note', label: t('music') },
  { value: 'book', icon: 'mdi-book-open-page-variant-outline', label: t('books') },
])
const selected = computed(() => choices.value.find((c) => c.value === kind.value))
const filtered = computed(() => Boolean(kind.value || status.value))
function reset() {
  kind.value = ''
  status.value = ''
}

const groups = computed(() => {
  const byDay = new Map()
  const day = new Intl.DateTimeFormat(locale.value, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  })
  const time = new Intl.DateTimeFormat(locale.value, { hour: '2-digit', minute: '2-digit' })
  const today = new Date()
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  for (const row of items.value) {
    const date = new Date(row.last_watched_at)
    const valid = Number.isFinite(date.getTime())
    const id = date.toDateString()
    if (!byDay.has(id)) {
      const label =
        id === today.toDateString()
          ? t('viewingHistory.today')
          : id === yesterday.toDateString()
            ? t('viewingHistory.yesterday')
            : valid
              ? day.format(date)
              : t('common.unknown')
      byDay.set(id, { id, label, entries: [] })
    }
    byDay.get(id).entries.push(describe(row, valid ? time.format(date) : ''))
  }
  return [...byDay.values()]
})

function describe(row, time) {
  const media = row.media_item
  const type = playbackTypeFor(row.content_type)
  const choice = choices.value.find((c) => c.value === type)
  const episode = type === 'episode' && row.show_title
  const accessibleTitle = getTitle(row, t('common.unknown'))
  const title = episode || accessibleTitle
  const subtitle = episode
    ? formatEpisodeTitle({
        includeShow: false,
        seasonNumber: row.season_number,
        episodeNumber: row.episode_number,
        episodeTitle: media?.title,
      })
    : [
        t('searchResultsPage.' + ({ music: 'track', episode: 'show' }[type] ?? type)),
        media?.release_date?.slice(0, 4),
      ]
        .filter(Boolean)
        .join(' · ')
  const completed = row.is_completed
  const gameTime =
    type === 'game' && Number.isFinite(row.progress_seconds) && row.progress_seconds > 0
      ? t('viewingHistory.gameTime', { duration: formatTime(row.progress_seconds) })
      : ''
  const progress =
    type === 'game' ? 0 : Math.min(100, Math.max(0, Math.round(row.progress_percentage || 0)))
  const label =
    type === 'book' || !row.duration_seconds
      ? progress + '%'
      : formatTime(row.progress_seconds) + ' / ' + formatTime(row.duration_seconds)
  const action = completed
    ? 'again'
    : { game: 'continuePlaying', music: 'continueListening', book: 'continueReading' }[type] ||
      'continue'
  return {
    row,
    type,
    time,
    title,
    accessibleTitle,
    run:
      row.play_count > 1
        ? t('viewingHistory.' + (type === 'game' ? 'gameNumber' : 'playNumber'), {
            n: row.play_number,
            total: row.play_count,
          })
        : '',
    subtitle,
    completed,
    gameTime,
    progress,
    label,
    action: t('viewingHistory.' + action),
    icon: choice.icon,
    art: getPosterUrl(row, { preferBackdrop: false, fallback: null }),
  }
}

async function load() {
  const page = nextPage.value
  if (!page) return
  request?.abort()
  const active = new AbortController()
  request = active
  loading.value = true
  error.value = false
  try {
    const data = await getViewingHistory(
      {
        page,
        per_page: pageSize,
        ...(kind.value ? { content_type: kind.value } : {}),
        ...(status.value ? { status: status.value } : {}),
      },
      active.signal,
    )
    if (active.signal.aborted) return
    const offset = (page - 1) * pageSize
    const combined = [...items.value.slice(0, offset), ...data.items]
    items.value = [...new Map(combined.map((row) => [row.guid, row])).values()]
    total.value = data.total
    // Live updates can move a row across pages. Advance by the requested page
    // even when deduplication leaves fewer than a full page of unique rows.
    nextPage.value = data.items.length && page * pageSize < data.total ? page + 1 : null
  } catch {
    if (!active.signal.aborted) error.value = true
  } finally {
    if (!active.signal.aborted) loading.value = false
  }
}

async function forget() {
  if (!target.value || deleting.value) return
  deleting.value = true
  try {
    if (await removeItem(target.value.row, items)) {
      total.value = Math.max(0, total.value - 1)
      // Deletion shifts server offsets. Refill the partial page on the next scroll.
      if (nextPage.value) nextPage.value = Math.floor(items.value.length / pageSize) + 1
      target.value = null
      if (!items.value.length && total.value) void load()
    } else {
      $q.notify({ type: 'negative', message: t('viewingHistory.deleteError') })
    }
  } finally {
    deleting.value = false
  }
}
watch(
  [kind, status],
  () => {
    items.value = []
    total.value = 0
    nextPage.value = 1
    void load()
  },
  { immediate: true },
)
onBeforeUnmount(() => request?.abort())
</script>

<style lang="scss" scoped>
.history-page {
  padding: clamp(20px, 3vw, 48px) clamp(16px, 4vw, 72px) 60px;
  color: #f5f6f8;
  background: #000;
  --line: #ffffff19;
  --muted: #a4a8b2;
  --accent: var(--streamarr-primary-ink, #82bcff);
}
.history {
  max-width: 1020px;
  margin: 0 auto;
}
.history-tools,
.tabs,
.day li,
.meta,
.completed,
.skeleton {
  display: flex;
  align-items: center;
}
.history-tools {
  gap: 8px 20px;
  flex-wrap: wrap-reverse;
  border-bottom: 1px solid var(--line);
}
h2 {
  line-height: 1.2;
  font-weight: 700;
  margin: 0;
  letter-spacing: -0.02em;
  font-size: 19px;
}
.media-filter {
  background: #17191e;
  border-radius: 12px;
  min-height: 44px;
}
.tabs {
  flex: 1 0 auto;
  gap: clamp(16px, 3vw, 30px);
}
button {
  cursor: pointer;
  background: none;
  color: inherit;
  border: 0;
  padding: 0;
  text-align: left;
  font: inherit;
}
button:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
  border-radius: 6px;
}
.tabs button {
  min-height: 46px;
  color: var(--muted);
  font-weight: 600;
  position: relative;
}
.tabs button[aria-pressed='true'] {
  color: white;
}
.tabs button[aria-pressed='true']::after {
  content: '';
  position: absolute;
  bottom: -1px;
  left: 0;
  right: 0;
  height: 3px;
  border-radius: 5px;
  background: var(--accent);
}
.count {
  margin-left: auto;
  font-size: 13px;
  color: var(--muted);
}
.day,
.loading {
  margin-top: 32px;
}
ul {
  padding: 0;
  margin: 10px 0 0;
  list-style: none;
}
.day li {
  gap: 16px;
  border-bottom: 1px solid var(--line);
  padding: 12px 0;
}
.day li:last-child {
  border-bottom: 0;
}
.watch {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  flex: 1;
  align-items: center;
  gap: 20px;
  min-width: 0;
}
.artwork {
  width: 72px;
  aspect-ratio: 2/3;
  position: relative;
  border-radius: 8px;
  display: grid;
  place-items: center;
  overflow: hidden;
  background: #17191e;
  color: var(--muted);
}
.artwork :deep(.q-img) {
  position: absolute;
  inset: 0;
  height: 100%;
}
.artwork.square {
  aspect-ratio: 1;
}
.play-icon {
  position: absolute;
  inset: auto 5px 5px auto;
  display: grid;
  place-items: center;
  background: #000b;
  color: white;
  width: 30px;
  height: 30px;
  border-radius: 50%;
}
.copy {
  min-width: 0;
  display: grid;
  gap: 4px;
}
.title,
.secondary {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.title {
  font-size: 18px;
  font-weight: 600;
  line-height: 1.32;
}
.secondary {
  font-size: 14px;
  color: #c5c8cf;
}
.meta,
.secondary {
  line-height: 1.35;
}
.meta {
  font-size: 13px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  gap: 12px;
  flex-wrap: wrap;
  row-gap: 2px;
}
.game-time {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.meta time:not(:last-child)::after {
  content: '·';
  margin-left: 0.6em;
}
.completed {
  gap: 4px;
  color: #92c7f5;
}
.progress {
  margin-top: 5px;
  max-width: 270px;
  color: var(--accent);
}
.action {
  color: #dfe3eb;
  font-weight: 600;
  border: 1px solid #ffffff24;
  border-radius: 24px;
  padding: 8px 18px;
  font-size: 14px;
}
.watch:is(:hover, :focus-visible) .action {
  color: #000;
  background: white;
}
.watch:is(:hover, :focus-visible) .play-icon {
  background: white;
  color: #101113;
}
.remove {
  color: var(--muted);
}
.remove:is(:hover, :focus-visible) {
  color: #ff9090;
}
.skeleton {
  padding: 16px 0;
  gap: 18px;
}
.notice,
.more {
  text-align: center;
  padding: 32px 0;
}
.notice {
  color: var(--muted);
  margin: 7vh auto;
}
.notice p {
  margin: 12px auto;
}
.notice :deep(.q-btn),
.more {
  color: var(--accent);
}
.delete-dialog {
  width: 410px;
  max-width: calc(100vw - 32px);
  border-radius: 16px;
  background: #15171c;
  padding: 8px;
}
.delete-dialog h2 {
  margin-bottom: 18px;
}
.delete-dialog p {
  color: #c5c8cf;
  margin: 6px 0 0;
}
@media (max-width: 660px) {
  .action {
    display: none;
  }
  .watch {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 14px;
  }
  .day li {
    gap: 6px;
  }
  .day,
  .loading {
    margin-top: 23px;
  }
  h2 {
    font-size: 17px;
  }
  .artwork {
    width: 64px;
  }
  .title {
    font-size: 16px;
  }
  .meta,
  .secondary {
    font-size: 12px;
  }
  .meta {
    gap: 7px;
    row-gap: 2px;
  }
  .media-filter {
    font-size: 13px;
    padding: 0 10px;
  }
  .media-filter :deep(.q-icon:first-child) {
    display: none;
  }
  .media-filter :deep(.q-icon:last-child) {
    margin-left: 4px;
  }
  .progress {
    max-width: 180px;
  }
}
@media (max-width: 480px) {
  .count {
    display: none;
  }
}
@media (max-width: 359px) {
  .artwork {
    width: 54px;
  }
  .watch {
    gap: 10px;
  }
}
</style>
