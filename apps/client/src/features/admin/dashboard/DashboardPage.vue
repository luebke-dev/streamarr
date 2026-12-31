<template>
  <q-page class="admin-dashboard">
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
    <div class="dash-grid">
      <div class="stack">
        <AdminPanel
          icon="mdi-play-circle-outline"
          :title="tr('activeStreams')"
          :count="data.sessions?.active_count"
          to="/admin/active-sessions"
          :action="tr('viewAll')"
        >
          <q-skeleton v-if="!data.sessions && !errors.sessions" dark height="74px" />
          <div v-else-if="!data.sessions" class="empty">{{ tr('noData') }}</div>
          <ActivePlaybackList
            v-else
            :rows="sessions"
            :parked-count="data.sessions.parked_count"
            :unavailable="data.sessions?.unavailable"
            :limit="5"
            @refresh="refresh"
          />
        </AdminPanel>

        <AdminPanel
          icon="mdi-download-outline"
          :title="tr('activeDownloads')"
          :count="data.queue && !(offline.length && !jobs.length) ? jobs.length : null"
          to="/admin/downloads"
          :action="tr('viewAll')"
        >
          <div v-if="offline.length" class="notice">
            {{ tr('unreachable') }} {{ offline.map((d) => d.label).join(', ') }}
          </div>
          <q-skeleton v-if="!data.queue && !errors.queue" dark height="72px" />
          <div class="empty" v-else-if="!jobs.length">
            {{ errors.queue || offline.length ? tr('noData') : tr('queueIdle') }}
          </div>
          <div
            class="entry"
            v-for="(job, index) in jobs"
            :key="[job.downloader, job.id || index].join('/')"
          >
            <q-icon
              :name="downloadStatusIcon(job.phase || job.status)"
              :color="job.phase ? downloadStatusColor(job.phase) : 'blue-4'"
              size="21px"
            />
            <div class="copy">
              <div class="ellipsis" :title="job.name">
                {{ job.name || job.downloader || job.id || tr('unknownJob') }}
              </div>
              <div class="muted">{{ detail(job) }}</div>
              <q-linear-progress
                v-if="job.progress != null || job.phase"
                :indeterminate="job.progress == null"
                rounded
                size="4px"
                :value="Math.min(1, (job.progress ?? 0) / 100)"
                :aria-label="job.name || tr('unknownJob')"
                :color="job.phase ? downloadStatusColor(job.phase) : 'blue-5'"
                class="q-mt-xs"
              />
            </div>
            <span class="percent" v-if="job.progress != null"
              >{{ Math.min(100, Math.floor(job.progress)) }}%</span
            >
          </div>
          <div v-if="jobs.length > 1 && data.queue.speed_bps > 0" class="queue-info">
            <q-icon name="mdi-arrow-down" />
            {{ formatSpeed(data.queue.speed_bps) }}
          </div>
        </AdminPanel>

        <AdminPanel
          id="system-load"
          icon="mdi-pulse"
          :title="tr('systemLoad')"
          to="/admin/monitor"
          :action="tr('history')"
        >
          <SystemResources :snapshot="data.resources" :failed="errors.resources" />
        </AdminPanel>
      </div>
      <aside class="stack">
        <router-link class="online admin-card" to="/admin/users">
          <q-icon class="admin-glyph" name="mdi-account-group-outline" size="20px" />
          <span>{{ tr('activeUsers') }}</span>
          <strong>{{ number(data.online?.count) }}</strong>
          <span v-if="data.summary" class="muted">/ {{ number(data.summary.users) }}</span>
          <q-icon name="mdi-chevron-right" size="20px" class="muted" />
        </router-link>

        <AdminPanel :title="tr('catalog')" icon="mdi-bookshelf">
          <template #extra>{{
            indexedTotal == null ? '–' : formatFileSize(indexedTotal)
          }}</template>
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
        </AdminPanel>
        <AdminPanel
          icon="mdi-tune-variant"
          :title="tr('systemInfo')"
          to="/admin/settings"
          :action="t('adminMenu.settings')"
        >
          <router-link
            class="entry"
            v-for="item in system"
            :key="item.path"
            :to="'/admin/' + item.path"
          >
            <span class="copy">{{ tr(item.label) }}</span><b>{{ number(item.count) }}</b
            ><q-icon class="muted" name="mdi-chevron-right" />
          </router-link>
          <div class="entry">
            <span class="copy">{{ tr('libraries') }}</span>
            <b>{{ number(data.summary?.libraries) }}</b>
          </div>
        </AdminPanel>
      </aside>
    </div>
  </q-page>
</template>

<script setup>
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { getStorageOverview } from 'src/features/admin/acquisition/acquisitionAdminService'
import { formatFileSize, formatSpeed, formatTime } from 'src/shared/composables/useMediaFormatters'
import {
  downloadEta,
  downloadStatusColor,
  downloadStatusIcon,
  isKnownStatus,
} from './downloadStatus'
import ActivePlaybackList from 'src/features/admin/sessions/ActivePlaybackList.vue'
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
const { data, catalog, indexedTotal, errors, failures, refresh, jobs, offline } = useDashboard()
const sourceLabels = {
  summary: 'catalog',
  queue: 'activeDownloads',
  online: 'activeUsers',
  sessions: 'activeStreams',
  resources: 'systemLoad',
}
const sessions = computed(() => data.sessions?.sessions || [])
function detail(job) {
  const eta = downloadEta(job)
  return [
    job.phase && status(job.phase),
    job.speed_bps > 0 ? formatSpeed(job.speed_bps) : !job.phase && status(job.status),
    eta && t('adminDownloads.remaining', { time: formatTime(eta) }),
    job.total_bytes > 0 &&
      formatFileSize(job.downloaded_bytes) + ' / ' + formatFileSize(job.total_bytes),
  ]
    .filter(Boolean)
    .join(' · ')
}
const system = computed(() => [
  { count: data.summary?.indexers, label: 'activeIndexers', path: 'indexers' },
  { count: data.summary?.downloaders, label: 'configured', path: 'downloaders' },
  {
    count: data.resources?.history?.at(-1)?.hosts?.length,
    label: 'runnerCount',
    path: 'coordinator',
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
.entry,
.online,
.queue-info {
  display: flex;
  align-items: center;
  gap: 12px;
}
.dash-grid,
.stack {
  display: grid;
  gap: var(--gap);
  align-content: start;
  min-width: 0;
}
.dash-grid {
  grid-template-columns: minmax(0, 1.65fr) minmax(325px, 1fr);
}
.online {
  padding: 14px var(--pad);
  gap: 8px;
  font-size: 15px;
  font-weight: 550;
  --icon-tone: #66daca;
  strong {
    margin-left: auto;
    font-size: 21px;
  }
}
.muted,
.queue-info {
  color: #a7acb6;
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
  padding: 10px var(--pad);
  justify-content: flex-end;
  gap: 5px;
  border-top: 1px solid var(--admin-line);
  .q-icon {
    color: #a3caff;
  }
}
.notice {
  color: #ffcb86;
  background: #e8a24a10;
  padding: 10px 16px;
  margin-bottom: 12px;
  border-radius: 10px;
  font-size: 14px;
  overflow-wrap: anywhere;
}
.empty {
  color: #a7acb6;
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
@media (max-width: 1090px) {
  .dash-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  aside.stack {
    display: contents;
  }
  .online {
    grid-row: 1;
  }
}
@media (max-width: 600px) {
  .online {
    padding-block: 10px;
  }
  .online .admin-glyph {
    width: 32px;
    height: 32px;
  }
  .entry {
    gap: 9px;
  }
  .copy .ellipsis:first-child {
    font-size: 14px;
  }
  .muted {
    font-size: 12px;
  }
}
</style>
