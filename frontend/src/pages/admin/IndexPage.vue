<template>
  <q-page class="admin-dashboard">
    <header class="dash-head">
      <h1>{{ tr('overview') }}</h1>
      <q-btn
        flat
        no-caps
        icon="mdi-refresh"
        :aria-label="tr('refresh')"
        :label="$q.screen.gt.xs ? tr('refresh') : undefined"
        :loading="busy"
        @click="refresh"
      />
    </header>
    <div v-if="failures.length" role="alert" class="notice">
      <q-icon name="mdi-alert-circle-outline" /> {{ tr('stale') }}
      {{ failures.map((key) => tr(sourceLabels[key])).join(', ') }}
    </div>
    <div class="metrics">
      <router-link
        v-for="card in metrics"
        :key="card.label"
        :to="'/admin/' + card.path"
        class="metric admin-card"
        :style="{ '--tone': card.color }"
      >
        <span class="glyph"><q-icon :name="'mdi-' + card.icon" size="21px" /></span>
        <div>
          <div class="muted">{{ tr(card.label) }}</div>
          <strong>{{ number(card.value) }}</strong>
          <small v-if="card.note">{{ card.note }}</small>
        </div>
      </router-link>
    </div>
    <div class="dash-grid">
      <div class="stack">
        <section class="admin-card" v-if="data.games?.length">
          <div class="panel-head">
            <h2>{{ tr('gameSessions') }} · {{ data.games.length }}</h2>
            <router-link to="/admin/active-sessions">{{ tr('viewAll') }}</router-link>
          </div>
          <GameSessionRow v-for="game in data.games.slice(0, 5)" :key="game.session_id" :game="game" />
        </section>
        <section class="admin-card" v-if="sessions.length">
          <div class="panel-head">
            <h2>{{ tr('transcoding') }}</h2>
            <router-link to="/admin/active-sessions">{{ tr('viewAll') }}</router-link>
          </div>
          <div class="entry" v-for="s in sessions.slice(0, 5)" :key="s.session_id">
            <q-icon name="mdi-play-circle-outline" size="22px" color="teal-4" />
            <div class="copy">
              <div class="ellipsis">{{ s.content_title || s.content_id }}</div>
              <div class="muted ellipsis">
                {{
                  [s.user_name || tr('unknownUser'), s.resolution, s.video_codec, s.audio_codec]
                    .filter(Boolean)
                    .join(' · ')
                }}
              </div>
            </div>
            {{ formatTime(s.duration_seconds) }}
          </div>
        </section>

        <section class="admin-card">
          <div class="panel-head">
            <h2>{{ tr('queueTitle') }}</h2>
            <q-btn
              v-if="typeof data.queue?.paused === 'boolean'"
              flat
              dense
              no-caps
              :icon="paused ? 'mdi-play' : 'mdi-pause'"
              :label="paused ? tr('resume') : tr('pause')"
              :aria-label="tr(paused ? 'resumeQueue' : 'pauseQueue')"
              :disable="errors.queue"
              :loading="changing"
              @click="toggleQueue"
            />
          </div>
          <div class="queue-info" v-if="counts">
            <span v-if="data.queue.speed_bps > 0">{{ formatSpeed(data.queue.speed_bps) }}</span>
            <span>{{ number(counts.queued) }} {{ tr('waiting') }}</span>
            <span v-if="counts.paused">{{ number(counts.paused) }} {{ tr('pausedShort') }}</span>
          </div>
          <div class="notice" role="alert" v-if="controlFailed">{{ tr('controlError') }}</div>
          <div v-if="offline.length" class="notice">
            {{ tr('unreachable') }} {{ offline.map((d) => d.label).join(', ') }}
          </div>
          <q-skeleton v-if="!data.queue && !errors.queue" height="72px" />
          <div class="empty" v-else-if="!jobs.length">
            {{ errors.queue || offline.length ? tr('noData') : tr('queueIdle') }}
          </div>
          <div
            class="entry"
            v-for="(job, index) in jobs.slice(0, 5)"
            :key="[job.downloader, job.id || index].join('/')"
          >
            <q-icon
              :name="downloadStatusIcon(job.status)"
              :color="job.status === 'paused' ? 'amber-5' : 'blue-4'"
              size="21px"
            />
            <div class="copy">
              <div class="ellipsis" :title="job.name">
                {{ job.name || job.downloader || job.id || tr('unknownJob') }}
              </div>
              <div class="muted">
                {{
                  [
                    status(job.status),
                    job.speed_bps > 0 && formatSpeed(job.speed_bps),
                    job.total_bytes > 0 &&
                      formatFileSize(job.downloaded_bytes) +
                        ' / ' +
                        formatFileSize(job.total_bytes),
                  ]
                    .filter(Boolean)
                    .join(' · ')
                }}
              </div>
              <q-linear-progress
                v-if="job.progress > 0"
                rounded
                size="4px"
                :value="Math.min(1, job.progress / 100)"
                :color="job.status === 'paused' ? 'amber-6' : 'blue-5'"
                class="q-mt-xs"
              />
            </div>
            <span class="percent" v-if="job.progress > 0"
              >{{ Math.min(100, Math.round(job.progress)) }}%</span
            >
          </div>
          <router-link class="panel-link" to="/admin/downloads"
            >{{ tr('allDownloads') }} <q-icon name="mdi-arrow-right"
          /></router-link>
        </section>

        <section class="admin-card">
          <div class="panel-head">
            <h2>{{ tr('recentDownloads') }}</h2>
            <router-link to="/admin/downloads">{{ tr('viewAll') }}</router-link>
          </div>
          <q-skeleton v-if="!data.recent && !errors.recent" height="72px" />
          <div class="empty" v-else-if="!data.recent?.length">
            {{ errors.recent ? tr('noData') : tr('noRecentDownloads') }}
          </div>
          <div v-for="dl in data.recent" :key="dl.guid" class="entry">
            <q-icon
              :name="downloadStatusIcon(dl.status)"
              :color="downloadStatusColor(dl.status)"
              size="21px"
            />
            <div class="copy">
              <div class="ellipsis" :title="dl.title">{{ dl.display_title || dl.title }}</div>
              <div class="muted ellipsis">
                {{ [dl.started_by_name, date(dl.created_at)].filter(Boolean).join(' · ') }}
              </div>
            </div>
            <span class="state">{{ status(dl.status) }}</span>
          </div>
        </section>
      </div>
      <aside class="stack">
        <section class="admin-card">
          <div class="panel-head">
            <h2>{{ tr('catalog') }}</h2>
          </div>
          <router-link
            class="entry"
            v-for="item in catalog"
            :key="item.key"
            :to="'/admin/libraries/' + item.path"
          >
            <q-icon :name="'mdi-' + item.icon" :style="{ color: item.color }" size="20px" />
            <span class="copy">{{ tr(item.key) }}</span>
            <b>{{ number(data.summary ? data.summary.catalog[item.type] || 0 : null) }}</b>
            <q-icon name="mdi-chevron-right" class="muted" />
          </router-link>
        </section>
        <section class="admin-card">
          <div class="panel-head">
            <h2>{{ tr('indexed') }}</h2>
            <b>{{ data.summary ? formatFileSize(total) : '–' }}</b>
          </div>
          <div v-if="total" class="storage-bar" aria-hidden="true">
            <span
              v-for="item in sizes"
              :key="item.key"
              :style="{ flex: item.size, background: item.color }"
            />
          </div>
          <div v-for="item in sizes" :key="item.key" class="disk-line">
            <span class="dot" :style="{ background: item.color }" /><span class="copy">{{
              tr(item.key)
            }}</span
            >{{ formatFileSize(item.size) }}
          </div>
          <q-expansion-item :label="tr('diskDetails')" icon="mdi-harddisk" @show="loadStorage">
            <q-linear-progress v-if="loadingStorage" indeterminate />
            <div v-else-if="!storage" class="empty">{{ tr('noData') }}</div>
            <div class="drive" v-for="disk in storage" :key="disk.label">
              <div>
                {{ disk.label }} ·
                {{ disk.total ? formatFileSize(disk.directory_size) : tr('noData') }}
              </div>
              <template v-if="disk.total">
                <q-linear-progress class="q-my-xs" rounded :value="disk.used / disk.total" />
                <small class="muted"
                  >{{ formatFileSize(disk.free) }} {{ tr('free') }} · {{ disk.usage_percent }}%
                  {{ tr('used') }}</small
                >
              </template>
            </div>
          </q-expansion-item>
        </section>
        <section class="admin-card">
          <div class="panel-head">
            <h2>{{ tr('systemInfo') }}</h2>
            <router-link to="/admin/settings">{{ t('adminMenu.settings') }}</router-link>
          </div>
          <router-link
            class="entry"
            v-for="item in system"
            :key="item.key"
            :to="'/admin/' + item.path"
          >
            <span class="copy">{{ tr(item.label) }}</span
            ><b>{{ number(data.summary?.[item.key]) }}</b
            ><q-icon class="muted" name="mdi-chevron-right" />
          </router-link>
        </section>
      </aside>
    </div>
  </q-page>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { getStorageOverview } from 'src/services/acquisitionAdminService'
import { formatFileSize, formatTime, formatSpeed } from 'src/composables/useMediaFormatters'
import { downloadStatusColor, downloadStatusIcon, isKnownStatus } from './downloadStatus'
import GameSessionRow from './GameSessionRow.vue'
import { useDashboard } from './useDashboard'

const { t, locale } = useI18n()
const tr = (key) => t('adminDashboard.' + key)
const number = (value) => (value == null ? '–' : value.toLocaleString(locale.value))
const date = (value) =>
  value && Number.isFinite(Date.parse(value))
    ? new Date(value).toLocaleString(locale.value, { dateStyle: 'short', timeStyle: 'short' })
    : ''
const status = (value) =>
  isKnownStatus(value) ? t('adminDownloads.statuses.' + value.toLowerCase()) : value
const {
  data,
  errors,
  failures,
  busy,
  refresh,
  changing,
  controlFailed,
  toggleQueue,
  counts,
  jobs,
  offline,
} = useDashboard()
const sourceLabels = {
  summary: 'catalog',
  queue: 'queueTitle',
  recent: 'recentDownloads',
  online: 'activeUsers',
  sessions: 'transcoding',
  games: 'gameSessions',
}
const paused = computed(() => data.queue?.paused === true)
const sessions = computed(() => data.sessions?.sessions?.filter((s) => s.is_active !== false) || [])
const metrics = computed(() => [
  {
    label: 'activeUsers',
    icon: 'account-group-outline',
    path: 'users',
    color: '#66daca',
    value: data.online?.count,
    note: data.summary && '/ ' + number(data.summary.users),
  },
  {
    label: 'transcoding',
    icon: 'movie-play',
    path: 'active-sessions',
    color: '#ac9aff',
    value: data.sessions?.active_count,
  },
  {
    label: 'activeDownloads',
    icon: 'download-outline',
    path: 'downloads',
    color: '#65baff',
    value: counts.value?.downloading,
  },
  {
    label: 'queueTitle',
    icon: 'playlist-play',
    path: 'downloads',
    color: '#f8be70',
    value: counts.value && counts.value.queued + counts.value.paused,
    note: paused.value ? tr('queuePaused') : '',
  },
])
const catalog = [
  { type: 'MOVIES', key: 'movies', path: 'movies', icon: 'movie-outline', color: '#af9afa' },
  { type: 'SHOWS', key: 'shows', path: 'shows', icon: 'television', color: '#60c6ed' },
  { type: 'GAMES', key: 'games', path: 'games', icon: 'gamepad-variant-outline', color: '#66daca' },
  { type: 'SONGS', key: 'tracks', path: 'music', icon: 'music-note-outline', color: '#f793bd' },
  {
    type: 'BOOKS',
    key: 'books',
    path: 'books',
    icon: 'book-open-page-variant-outline',
    color: '#f8be70',
  },
]
const system = [
  { key: 'indexers', label: 'activeIndexers', path: 'indexers' },
  { key: 'downloaders', label: 'configured', path: 'downloaders' },
  { key: 'libraries', label: 'libraries', path: 'setup' },
]
const sizes = computed(() => {
  const values = data.summary?.indexed_bytes || {}
  const rows = catalog.map((item) => ({ ...item, size: values[item.type] || 0 }))
  rows[1].size += (values.EPISODES || 0) + (values.SEASONS || 0)
  const rest =
    Object.values(values).reduce((a, b) => a + b, 0) - rows.reduce((a, b) => a + b.size, 0)
  return [...rows, { key: 'other', color: '#8997ac', size: rest }]
    .filter((item) => item.size > 0)
    .sort((a, b) => b.size - a.size)
})
const total = computed(() => sizes.value.reduce((a, b) => a + b.size, 0))
const storage = ref(null)
const loadingStorage = ref(false)
async function loadStorage() {
  if (loadingStorage.value || storage.value) return
  loadingStorage.value = true
  try {
    const res = await getStorageOverview()
    storage.value = [
      ...Object.entries(res.libraries).map(([key, value]) => ({
        ...value,
        label: catalog.some((item) => item.path === key) ? tr(key) : key,
      })),
      { ...res.downloads, label: tr('storage.downloads') },
      { ...res.temp, label: tr('storage.transcodes') },
    ]
  } catch {
    storage.value = null
  } finally {
    loadingStorage.value = false
  }
}
</script>

<style scoped lang="scss">
.admin-dashboard {
  max-width: 1540px;
  margin: auto;
  padding: clamp(14px, 2.4vw, 36px);
  font-variant-numeric: tabular-nums;
  --gap: clamp(12px, 1.5vw, 22px);
  --pad: clamp(14px, 1.55vw, 22px);
}
.dash-head,
.panel-head,
.entry,
.metric,
.panel-link,
.disk-line,
.queue-info {
  display: flex;
  align-items: center;
  gap: 12px;
}
.dash-head,
.panel-head {
  justify-content: space-between;
}
.dash-head {
  margin-bottom: 20px;
}
h1,
h2 {
  margin: 0;
  line-height: 1.28;
  font-weight: 650;
  letter-spacing: -0.02em;
}
h1 {
  font-size: clamp(24px, 2.4vw, 32px);
}
h2 {
  font-size: 17px;
}
.panel-head {
  padding: 14px var(--pad);
  min-height: 60px;
}
.metrics,
.dash-grid,
.stack {
  display: grid;
  gap: var(--gap);
  align-content: start;
  min-width: 0;
}
.metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-bottom: var(--gap);
}
.dash-grid {
  grid-template-columns: minmax(0, 1.8fr) minmax(330px, 1fr);
}
.metric {
  padding: var(--pad);
  gap: 14px;
}
.glyph {
  display: grid;
  place-items: center;
  flex: none;
  width: 42px;
  height: 42px;
  border-radius: 13px;
  color: var(--tone);
  background: color-mix(in srgb, var(--tone) 12%, transparent);
}
.metric strong {
  font-size: 26px;
  line-height: 1.2;
}
.metric small {
  margin-left: 7px;
  color: #bbb;
  font-size: 13px;
}
.muted,
.queue-info {
  color: #aaa;
  font-size: 13px;
}
a {
  color: inherit;
  text-decoration: none;
}
a:hover {
  background: #ffffff08;
}
a:focus-visible {
  outline: 2px solid #68b7ff;
  outline-offset: -2px;
}
.panel-head a,
.panel-link,
.panel-head :deep(.q-btn) {
  color: #83c0ff;
  font-size: 13px;
  font-weight: 600;
}
.panel-link,
.entry {
  padding: 13px var(--pad);
  border-top: 1px solid #ffffff0f;
}
.panel-link {
  justify-content: center;
  gap: 6px;
}
.copy {
  min-width: 0;
  flex: 1;
}
.copy .ellipsis:first-child {
  font-weight: 500;
  font-size: 15px;
}
.state {
  font-size: 12px;
  padding: 4px 9px;
  border-radius: 8px;
  background: #ffffff0b;
  color: #ddd;
}
.percent {
  font-weight: 600;
}
.queue-info {
  padding: 0 var(--pad) 14px;
  flex-wrap: wrap;
  gap: 4px 16px;
}
.notice {
  color: #ffcb86;
}
.notice {
  background: #e8a24a10;
  padding: 10px 16px;
  margin-bottom: 12px;
  border-radius: 10px;
  font-size: 14px;
  overflow-wrap: anywhere;
}
.empty {
  color: #aaa;
  text-align: center;
  padding: 24px 12px;
}
.storage-bar {
  display: flex;
  gap: 3px;
  height: 10px;
  border-radius: 10px;
  overflow: hidden;
  margin: 0 var(--pad) 10px;
}
.disk-line {
  padding: 5px var(--pad);
  font-size: 13px;
}
.dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
.drive {
  padding: 8px var(--pad);
}
.admin-card {
  min-width: 0;
  overflow: hidden;
}
:deep(.q-expansion-item) {
  border-top: 1px solid #ffffff10;
  margin-top: 12px;
}
@media (max-width: 1180px) {
  .metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 1090px) {
  .dash-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 600px) {
  .metric {
    align-items: start;
    gap: 8px;
    flex-direction: column;
    position: relative;
    padding: 12px;
  }
  .glyph {
    width: 28px;
    height: 28px;
    border-radius: 8px;
  }
  .metric strong {
    font-size: 22px;
  }
  .entry {
    gap: 9px;
  }
  .copy .ellipsis:first-child {
    font-size: 14px;
  }
  .muted,
  .metric small {
    font-size: 12px;
  }
  .panel-head {
    gap: 6px;
  }
  h2 {
    font-size: 16px;
  }
  .state {
    max-width: 38%;
    overflow-wrap: anywhere;
  }
}
</style>
