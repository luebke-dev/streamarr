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
    <div
      v-for="alert in data.summary?.storage_alerts || []"
      :key="alert.name"
      role="alert"
      class="notice"
    >
      <q-icon name="mdi-harddisk" />
      {{ tr('storage.' + alert.name) }} · {{ tr('storage.' + alert.level) }}
      <span v-if="alert.free != null">{{ formatFileSize(alert.free) }} {{ tr('free') }}</span>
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
        <section class="admin-card" v-if="data.sessions">
          <div class="panel-head">
            <h2>{{ tr('activeStreams') }} · {{ sessions.length }}</h2>
            <router-link to="/admin/active-sessions">{{ tr('viewAll') }}</router-link>
          </div>
          <ActivePlaybackList
            :rows="sessions"
            :unavailable="data.sessions?.unavailable"
            :limit="5"
            @refresh="refresh"
          />
        </section>

        <section class="admin-card" aria-labelledby="system-load">
          <div class="panel-head">
            <h2 id="system-load">{{ tr('systemLoad') }}</h2>
            <router-link to="/admin/monitor">{{ tr('history') }}</router-link>
          </div>
          <SystemResources :snapshot="data.resources" :failed="errors.resources" />
        </section>

        <section class="admin-card">
          <div class="panel-head">
            <h2>
              {{ tr('activeDownloads')
              }}<template v-if="jobs.length"> · {{ jobs.length }}</template>
            </h2>
            <router-link to="/admin/downloads">{{ tr('viewAll') }}</router-link>
          </div>
          <div class="queue-info" v-if="jobs.length && data.queue.speed_bps > 0">
            {{ formatSpeed(data.queue.speed_bps) }}
          </div>
          <div v-if="offline.length" class="notice">
            {{ tr('unreachable') }} {{ offline.map((d) => d.label).join(', ') }}
          </div>
          <q-skeleton v-if="!data.queue && !errors.queue" height="72px" />
          <div class="empty" v-else-if="!jobs.length">
            {{ errors.queue || offline.length ? tr('noData') : tr('queueIdle') }}
          </div>
          <div
            class="entry"
            v-for="(job, index) in jobs"
            :key="[job.downloader, job.id || index].join('/')"
          >
            <q-icon :name="downloadStatusIcon(job.status)" color="blue-4" size="21px" />
            <div class="copy">
              <div class="ellipsis" :title="job.name">
                {{ job.name || job.downloader || job.id || tr('unknownJob') }}
              </div>
              <div class="muted">
                {{
                  [
                    status(job.status),
                    downloadEta(job) &&
                      t('adminDownloads.remaining', { time: formatTime(downloadEta(job)) }),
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
                color="blue-5"
                class="q-mt-xs"
              />
            </div>
            <span class="percent" v-if="job.progress > 0"
              >{{ Math.min(100, Math.round(job.progress)) }}%</span
            >
          </div>
        </section>
      </div>
      <aside class="stack">
        <section class="admin-card">
          <div class="panel-head">
            <h2>{{ tr('catalog') }}</h2>
            <b>{{ indexedTotal == null ? '–' : formatFileSize(indexedTotal) }}</b>
          </div>
          <div v-if="indexedTotal" class="storage-bar" aria-hidden="true">
            <span
              v-for="item in catalog.filter((row) => row.size > 0)"
              :key="item.key"
              :style="{ flex: item.size, background: item.color }"
            />
          </div>
          <component
            :is="item.path ? 'router-link' : 'div'"
            v-for="item in catalog"
            :key="item.key"
            class="entry catalog-row"
            :to="item.path ? '/admin/libraries/' + item.path : undefined"
          >
            <q-icon :name="'mdi-' + item.icon" :style="{ color: item.color }" size="20px" />
            <span class="copy">
              {{ tr(item.key) }}
              <span v-if="item.games" class="muted catalog-count">
                {{
                  t('adminDashboard.gamesAvailable', {
                    present: number(item.games.pc + item.games.retro + item.games.other),
                    total: number(item.count),
                  })
                }}
                <span class="catalog-count">{{ trGames(item.games) }}</span>
              </span>
              <span v-else-if="item.count != null" class="muted catalog-count">
                {{
                  item.withFiles == null
                    ? t('adminDashboard.catalogTotal', { total: number(item.count) })
                    : t('adminDashboard.catalogCoverage', {
                        present: number(item.withFiles),
                        total: number(item.count),
                      })
                }}
              </span>
            </span>
            <b>{{ item.size == null ? '–' : formatFileSize(item.size) }}</b>
            <q-icon v-if="item.path" name="mdi-chevron-right" class="muted" />
          </component>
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
            :key="item.path"
            :to="'/admin/' + item.path"
          >
            <span class="copy">{{ tr(item.label) }}</span
            ><b>{{ number(item.count) }}</b
            ><q-icon class="muted" name="mdi-chevron-right" />
          </router-link>
          <div class="entry">
            <span class="copy">{{ tr('libraries') }}</span>
            <b>{{ number(data.summary?.libraries) }}</b>
          </div>
        </section>
      </aside>
    </div>
  </q-page>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { getStorageOverview } from 'src/services/acquisitionAdminService'
import { formatFileSize, formatSpeed, formatTime } from 'src/composables/useMediaFormatters'
import { downloadEta, downloadStatusIcon, isKnownStatus } from './downloadStatus'
import ActivePlaybackList from './ActivePlaybackList.vue'
import SystemResources from './SystemResources.vue'
import { useDashboard } from './useDashboard'

const { t, locale } = useI18n()
const tr = (key) => t('adminDashboard.' + key)
const number = (value) => (value == null ? '–' : value.toLocaleString(locale.value))
const trGames = ({ pc, retro, other }) =>
  [
    t('adminDashboard.pcGames', { count: number(pc) }),
    t('adminDashboard.retroGames', { count: number(retro) }),
    other > 0 && t('adminDashboard.otherGames', { count: number(other) }),
  ]
    .filter(Boolean)
    .join(' · ')
const status = (value) =>
  isKnownStatus(value) ? t('adminDownloads.statuses.' + value.toLowerCase()) : value
const { data, catalog, indexedTotal, errors, failures, busy, refresh, jobs, offline } =
  useDashboard()
const sourceLabels = {
  summary: 'catalog',
  queue: 'activeDownloads',
  online: 'activeUsers',
  sessions: 'activeStreams',
  resources: 'systemLoad',
}
const sessions = computed(() => data.sessions?.sessions || [])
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
    label: 'activeStreams',
    icon: 'movie-play',
    path: 'active-sessions',
    color: '#ac9aff',
    value: data.sessions?.sessions?.length,
  },
])
const system = computed(() => [
  { count: data.summary?.indexers, label: 'activeIndexers', path: 'indexers' },
  { count: data.summary?.downloaders, label: 'configured', path: 'downloaders' },
  {
    count: data.resources?.history?.at(-1)?.hosts?.length,
    label: 'runnerCount',
    path: 'lightrays',
  },
])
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
        label: catalog.value.some((item) => item.path === key) ? tr(key) : key,
      })),
      { ...res.downloads, label: tr('storage.downloads') },
      { ...res.temp, label: tr('storage.temp') },
      ...(res.cache ? [{ ...res.cache, label: tr('storage.cache') }] : []),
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
  grid-template-columns: repeat(2, minmax(0, 1fr));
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
.panel-head :deep(.q-btn) {
  color: #83c0ff;
  font-size: 13px;
  font-weight: 600;
}
.entry {
  padding: 13px var(--pad);
  border-top: 1px solid #ffffff0f;
}
.copy {
  min-width: 0;
  flex: 1;
}
.copy .ellipsis:first-child {
  font-weight: 500;
  font-size: 15px;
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
.catalog-count {
  display: block;
  overflow-wrap: anywhere;
}
.catalog-row b {
  white-space: nowrap;
}
div.catalog-row {
  padding-right: calc(var(--pad) + 26px);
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
}
</style>
