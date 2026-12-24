<template>
  <div class="media-layer" @pointerdown.self.stop="$emit('dismiss')">
    <section
      class="video-picker"
      role="dialog"
      :aria-label="t('playPage.gameVideo')"
      @keydown.esc.stop="$emit('dismiss')"
    >
      <header>
        <q-icon name="mdi-multimedia" size="21px" />
        <strong class="col ellipsis"
          >{{ t('playPage.gameVideo')
          }}<template v-if="device"> · {{ device.name || device.browser }}</template></strong
        >
        <q-btn
          flat
          round
          dense
          icon="mdi-close"
          :aria-label="t('playPage.cancel')"
          @click="$emit('dismiss')"
        />
      </header>
      <nav>
        <button
          v-for="tab in tabs"
          :key="tab.key"
          :data-tab="tab.key"
          :aria-pressed="tab.key === category"
          @click="select(tab.key)"
        >
          {{ t(tab.label) }}
        </button>
      </nav>
      <header v-if="show">
        <q-btn
          flat
          dense
          round
          icon="mdi-arrow-left"
          :aria-label="t('playPage.cancel')"
          @click="browse(1)"
        />
        <strong class="col ellipsis">{{ show.title }}</strong>
        <select v-if="seasons.length" v-model="season" :aria-label="t('playPage.gameSeason')">
          <option v-for="(row, i) in seasons" :key="row.season.guid" :value="i">
            {{ t('playPage.gameSeason') }} {{ row.season.sequence_number ?? i + 1 }}
          </option>
        </select>
      </header>
      <label v-else-if="category !== 'resume' && category !== 'devices'" class="search">
        <q-icon name="mdi-magnify" size="20px" />
        <input
          type="search"
          v-model="query"
          maxlength="200"
          :placeholder="t('playPage.mediaSearch')"
          @input="schedule"
          @keydown.enter.prevent="browse(1)"
        />
      </label>
      <div ref="list" class="results" :key="category + page + season + (show?.guid || '')">
        <div v-if="busy || loading" class="q-pa-md text-center"><q-spinner /></div>
        <p v-else-if="error || (failed && category === 'resume')" class="q-pa-md">
          {{ t('playPage.gameVideoError') }}
        </p>
        <p v-else-if="!rows.length" class="q-pa-md">
          {{ t(category === 'SONGS' ? 'playPage.noSongs' : 'playPage.gameVideoEmpty') }}
        </p>
        <q-list v-else>
          <q-item
            v-for="(item, index) in rows"
            :class="{ highlighted: index === cursor }"
            :key="item.episode_guid || item.movie_guid || item.media_item.guid"
            clickable
            @click="choose(item)"
          >
            <q-item-section avatar
              ><q-icon
                :name="
                  category === 'devices'
                    ? 'mdi-devices'
                    : item.song_guid
                      ? 'mdi-music-note'
                      : item.movie_guid
                        ? 'mdi-movie-outline'
                        : 'mdi-television-play'
                "
            /></q-item-section>
            <q-item-section>
              <q-item-label class="ellipsis">{{
                item.show_title || item.media_item?.title
              }}</q-item-label>
              <q-item-label
                v-if="item.device?.current_media_title"
                class="text-grey-4 ellipsis"
                caption
                >{{ item.device.current_media_title }}</q-item-label
              >
              <q-item-label v-if="item.episode_guid" class="text-grey-4 ellipsis" caption
                >S{{ item.season_number }} E{{ item.episode_number }} ·
                {{ item.media_item?.title }}</q-item-label
              >
              <q-item-label v-else-if="item.media_item?.release_date" class="text-grey-4" caption>{{
                item.media_item.release_date.slice(0, 4)
              }}</q-item-label>
            </q-item-section>
            <q-item-section side
              ><q-icon
                v-if="category === 'devices'"
                :name="
                  device?.device_id === item.device?.device_id ? 'mdi-check' : 'mdi-chevron-right'
                " />
              <q-icon v-else :name="item.series ? 'mdi-chevron-right' : 'mdi-play'"
            /></q-item-section>
          </q-item>
        </q-list>
      </div>
      <footer v-if="!show && pages > 1">
        <q-btn flat dense :disable="page <= 1" icon="mdi-chevron-left" @click="browse(page - 1)" />
        {{ page }} / {{ pages }}
        <q-btn
          flat
          dense
          :disable="page >= pages"
          icon="mdi-chevron-right"
          @click="browse(page + 1)"
        />
      </footer>
    </section>
  </div>
</template>
<script setup>
import { otherOnlineDevices } from 'src/shared/devices/onlineDevices'
import { getMyDevices } from 'src/services/mediaComponentsService'
import { ref, computed, nextTick, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { listMediaItems, getShowHierarchy } from 'src/composables/useUnifiedMedia'
const props = defineProps({
  device: Object,
  currentDeviceId: String,
  history: Array,
  busy: Boolean,
  failed: Boolean,
})
const emit = defineEmits(['play', 'dismiss', 'target'])
const { t } = useI18n()
const tabs = [
  { key: 'resume', label: 'viewingHistory.continue' },
  { key: 'MOVIES', label: 'movies' },
  { key: 'SHOWS', label: 'shows' },
  { key: 'SONGS', label: 'music' },
  { key: 'devices', label: 'settings.devices' },
]
const category = ref('resume'),
  query = ref(''),
  page = ref(1),
  pages = ref(1)
const show = ref(null),
  season = ref(0),
  seasons = ref([]),
  results = ref([])
const loading = ref(false),
  error = ref(false)
let version = 0,
  timer
const rows = computed(() => {
  if (category.value === 'resume') return props.history
  if (!show.value) return results.value
  const group = seasons.value[season.value]
  return (group?.episodes || []).map((ep) => ({
    episode_guid: ep.guid,
    media_item: ep,
    show_title: show.value.title,
    show_guid: show.value.guid,
    season_number: group.season.sequence_number,
    episode_number: ep.sequence_number,
  }))
})
const cursor = ref(-1)
const list = ref(null)
function navigate(action) {
  if (action === 'back') return show.value ? browse(1) : emit('dismiss')
  if (action === 'left' || action === 'right') {
    const step = action === 'left' ? -1 : 1
    const index = tabs.findIndex((tab) => tab.key === category.value)
    return select(tabs[(index + step + tabs.length) % tabs.length].key)
  }
  if (loading.value || props.busy || error.value) return
  if (action === 'rewind' || action === 'forward') {
    const step = action === 'rewind' ? -1 : 1
    cursor.value = -1
    if (show.value)
      season.value = Math.max(0, Math.min(seasons.value.length - 1, season.value + step))
    else if (pages.value > 1) browse(Math.max(1, Math.min(pages.value, page.value + step)))
    return
  }
  if (!rows.value.length) return
  if (action === 'activate') return choose(rows.value[Math.max(0, cursor.value)])
  if (action !== 'up' && action !== 'down') return
  cursor.value = Math.max(
    0,
    Math.min(rows.value.length - 1, cursor.value + (action === 'up' ? -1 : 1)),
  )
  nextTick(() => list.value?.querySelector('.highlighted')?.scrollIntoView?.({ block: 'nearest' }))
}
defineExpose({ navigate })

function select(key) {
  category.value = key
  query.value = ''
  browse(1)
}
function schedule() {
  clearTimeout(timer)
  version++
  loading.value = true
  timer = setTimeout(() => browse(1), 300)
}
async function browse(number, series = null) {
  cursor.value = -1
  clearTimeout(timer)
  const id = ++version
  error.value = false
  loading.value = false
  pages.value = 1
  page.value = number
  show.value = series
  seasons.value = []
  season.value = 0
  if (category.value === 'resume') return
  loading.value = true
  try {
    if (category.value === 'devices') {
      const data = await getMyDevices({ page_size: 50 })
      if (version !== id) return
      const devices = otherOnlineDevices(data.items || [], props.currentDeviceId)
      results.value = [
        { device: null, media_item: { guid: 'local', title: t('remoteControl.localPlayback') } },
        ...devices.map((device) => ({
          device,
          media_item: {
            guid: device.device_id,
            title:
              device.name || device.browser || device.platform || t('remoteControl.unknownDevice'),
          },
        })),
      ]
    } else if (series) {
      const data = await getShowHierarchy(series.guid)
      if (version !== id) return
      seasons.value = data.seasons.filter((s) => s.episodes?.length)
      season.value = Math.max(
        0,
        seasons.value.findIndex((s) => s.season.sequence_number === 1),
      )
    } else {
      const data = await listMediaItems({
        media_type: category.value,
        page: number,
        per_page: 30,
        search_term: query.value.trim() || undefined,
        availability: category.value === 'MOVIES' && !query.value.trim() ? 'local' : undefined,
      })
      if (version !== id) return
      pages.value = data.total_pages || Math.ceil(data.total / 30) || 1
      results.value = data.items.map((item) => ({
        media_item: item,
        movie_guid: category.value === 'MOVIES' ? item.guid : null,
        song_guid: category.value === 'SONGS' ? item.guid : null,
        series: category.value === 'SHOWS',
      }))
    }
  } catch {
    if (version === id) error.value = true
  } finally {
    if (version === id) loading.value = false
  }
}
function choose(item) {
  if (category.value === 'devices') return emit('target', item.device)
  if (item.series) return browse(1, item.media_item)
  const previous = props.history.find(
    (h) => (h.episode_guid || h.movie_guid) === (item.episode_guid || item.movie_guid),
  )
  emit(
    'play',
    { ...item, progress_seconds: previous?.progress_seconds || item.progress_seconds || 0 },
    item.song_guid ? rows.value.filter((r) => r.song_guid).map((r) => r.media_item) : null,
  )
}
onBeforeUnmount(() => {
  version++
  clearTimeout(timer)
})
</script>
<style scoped>
.media-layer {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  z-index: 28;
  background: #02071055;
}
.video-picker {
  display: flex;
  flex-direction: column;
  width: min(460px, 94%);
  max-height: 92%;
  background: var(--game-panel, #101a29);
  border: 1px solid #ffffff24;
  color: white;
  border-radius: 18px;
  box-shadow: 0 6px 24px #0006;
  overflow: hidden;
  padding: 8px 12px;
}
header,
footer,
.search,
nav {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  padding: 0 4px;
  min-height: 40px;
}
nav {
  background: #0004;
  border-radius: 12px;
  padding: 3px;
  gap: 2px;
  overflow-x: auto;
  flex-shrink: 0;
}
nav button,
select,
input {
  color: inherit;
  background: transparent;
  border: 0;
  font: inherit;
}
nav button {
  flex: 1;
  padding: 7px 8px;
  border-radius: 9px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
nav button[aria-pressed='true'] {
  background: var(--game-active, #2866c8);
}
.search,
select {
  background: #ffffff10;
  border-radius: 10px;
  padding: 7px 10px;
  margin-top: 6px;
}
select option {
  background: #101a29;
}
input {
  width: 100%;
  user-select: text;
  outline: none;
}
.results {
  overflow: auto;
  touch-action: pan-y;
  overscroll-behavior: contain;
  min-height: 46px;
}
.results :deep(.q-item) {
  border-radius: 10px;
  padding: 8px;
}
.results :deep(.q-item__section--avatar) {
  min-width: 32px;
  padding-right: 6px;
  color: #93caff;
}
footer {
  justify-content: center;
  gap: 20px;
  font-variant-numeric: tabular-nums;
}
.highlighted {
  background: rgba(255, 255, 255, 0.15);
  box-shadow: inset 3px 0 var(--q-primary);
}
</style>
