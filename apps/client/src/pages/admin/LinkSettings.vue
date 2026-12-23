<template>
  <section class="link-settings">
    <header class="row q-col-gutter-sm q-mb-lg" :class="inSetup ? 'items-start' : 'items-center'">
      <div v-if="inSetup" class="col text-grey-4">
        <p>{{ t('setupGuide.linkServices') }}</p>
        <div class="text-caption text-grey-5">{{ t('setupGuide.linkChoice') }}</div>
        <q-btn
          flat
          dense
          no-caps
          color="blue-3"
          class="q-mt-xs"
          icon-right="mdi-open-in-new"
          :label="t('cloud.learn')"
          @click="openExternalUrl('https://streamarr.luebke.dev/link/')"
        />
      </div>
      <div v-else class="col">
        <h1 class="text-h4 q-ma-none">Streamarr Link</h1>
        <div class="text-grey-5 q-mt-xs">{{ t('cloud.subtitle') }}</div>
      </div>
      <q-btn
        flat
        round
        icon="mdi-refresh"
        :aria-label="t('cloud.refresh')"
        :loading="busy"
        @click="load()"
      >
        <q-tooltip>{{ t('cloud.refresh') }}</q-tooltip>
      </q-btn>
    </header>
    <q-linear-progress v-if="busy && !state" indeterminate />
    <q-banner
      v-if="error || state?.offline"
      role="alert"
      rounded
      class="bg-grey-10 text-warning q-mb-md"
    >
      {{ t('cloud.' + (error || 'offline')) }}
    </q-banner>
    <div v-if="state" class="row q-col-gutter-md">
      <div :class="panelClass">
        <q-card flat bordered dark class="full-height">
          <q-card-section>
            <div class="row items-center q-gutter-sm q-mb-md">
              <q-icon name="mdi-link-variant" size="24px" />
              <h2 class="text-h6 col q-mb-none">{{ t('cloud.account') }}</h2>
              <q-chip
                role="status"
                dense
                :color="connection[1]"
                :text-color="connection[1] === 'warning' ? 'black' : 'white'"
                >{{ t('cloud.' + connection[0]) }}</q-chip
              >
            </div>
            <template v-if="!state.configured">
              <p>{{ t('cloud.configure') }}</p>
              <code>STREAMARR_CLOUD_URL</code>
              <div class="q-mt-md">
                <q-btn
                  flat
                  no-caps
                  icon-right="mdi-open-in-new"
                  :label="t('cloud.learn')"
                  @click="openExternalUrl('https://streamarr.luebke.dev/link/')"
                />
              </div>
            </template>
            <template v-else-if="state.connected">
              <div class="text-subtitle1 cloud-value">
                {{ state.email || t('cloud.connected') }}
              </div>
              <div
                v-if="['pilot', 'monthly', 'yearly', 'base'].includes(state.plan)"
                class="text-grey-5"
              >
                {{ t('cloud.' + state.plan) }}
              </div>
              <p class="text-body2 q-mt-sm q-mb-none">{{ t('cloud.included') }}</p>
              <q-btn
                v-if="!inSetup && state.account_url"
                class="q-mt-sm q-mr-sm"
                outline
                no-caps
                icon-right="mdi-open-in-new"
                :label="t('cloud.manageAccount')"
                @click="openExternalUrl(state.account_url)"
              />
              <q-btn
                v-if="!inSetup && state.billing_url"
                class="q-mt-sm"
                outline
                no-caps
                icon-right="mdi-open-in-new"
                :label="t('cloud.billing')"
                @click="openExternalUrl(state.billing_url)"
              />
            </template>
            <template v-else-if="!state.offline">
              <p class="text-grey-5">{{ t('cloud.intro') }}</p>
              <div v-if="state.account_url" class="text-caption text-grey-5 cloud-value q-mb-sm">
                {{ state.account_url }}
              </div>
              <q-btn
                v-if="!state.url"
                no-caps
                color="primary"
                :disable="busy"
                :label="t('cloud.start')"
                @click="load('start')"
              />
              <template v-else>
                <div class="q-mb-sm">
                  {{ t('cloud.match') }} <code>{{ state.fingerprint }}</code>
                </div>
                <q-btn
                  v-if="state.approval"
                  color="primary"
                  no-caps
                  :disable="busy"
                  :label="t('cloud.confirm', { email: state.email })"
                  @click="load('activate')"
                />
                <q-btn
                  v-else
                  @click="openExternalUrl(state.url)"
                  color="primary"
                  no-caps
                  icon-right="mdi-open-in-new"
                  :label="t('cloud.login')"
                />
              </template>
            </template>
            <div v-if="state.fingerprint" class="q-mt-md">
              <q-btn
                flat
                no-caps
                color="red-4"
                :disable="busy"
                :label="t('cloud.unlink')"
                @click="unlink"
              />
            </div>
          </q-card-section>
        </q-card>
      </div>
      <div v-if="!inSetup" class="col-12 col-md-6">
        <q-card dark flat bordered class="full-height">
          <q-card-section>
            <h2 class="text-h6 q-mt-none q-mb-md">
              <q-icon name="mdi-pulse" class="q-mr-sm" />{{ t('cloud.diagnostics') }}
            </h2>
            <dl class="cloud-data">
              <dt>{{ t('cloud.endpoint') }}</dt>
              <dd>{{ state.endpoint || '—' }}</dd>
              <dt>{{ t('cloud.fingerprint') }}</dt>
              <dd>
                <code>{{ state.fingerprint || '—' }}</code>
              </dd>
              <dt>{{ t('cloud.response') }}</dt>
              <dd>{{ state.api_ms == null ? '—' : state.api_ms + ' ms' }}</dd>
              <dt>{{ t('cloud.checked') }}</dt>
              <dd>{{ timestamp(state.checked_at) }}</dd>
            </dl>
            <q-btn
              v-if="state.fingerprint"
              no-caps
              outline
              color="blue-3"
              icon="mdi-connection"
              :disable="busy"
              :label="t('cloud.check')"
              @click="load()"
            />
          </q-card-section>
        </q-card>
      </div>
      <div v-if="paused" class="col-12">
        <q-banner rounded role="status" class="bg-grey-10 text-warning">
          <template #avatar><q-icon name="mdi-pause-circle-outline" /></template>
          {{ t('cloud.paused') }}
        </q-banner>
      </div>
      <div v-if="!inSetup && state.connected" class="col-12">
        <q-card dark flat bordered>
          <q-card-section>
            <h2 class="text-h6 q-mt-none q-mb-md">
              <q-icon name="mdi-chart-bar" class="q-mr-sm" />{{ t('cloud.usage') }}
            </h2>
            <div v-if="current" class="row q-col-gutter-lg items-center">
              <div class="col-12 col-md-4">
                <div class="text-grey-5">{{ t('cloud.current') }}</div>
                <div class="text-h4">
                  {{ traffic(current.updated ? current.bytes : state.used_bytes) }}
                  <span v-if="state.limit_bytes" class="text-h6 text-grey-5">
                    / {{ traffic(state.limit_bytes) }}
                  </span>
                </div>
                <q-linear-progress
                  v-if="state.limit_bytes"
                  class="q-my-sm"
                  rounded
                  size="8px"
                  :color="paused ? 'warning' : 'primary'"
                  :value="Math.min(1, (current.bytes || state.used_bytes || 0) / state.limit_bytes)"
                />
                <div v-if="projection != null && !paused" class="text-body2 q-my-xs">
                  {{ t('cloud.projection', { amount: traffic(projection) }) }}
                </div>
                <div class="text-caption text-grey-5">
                  {{ t('cloud.lastUsage') }} {{ timestamp(current.updated) }}
                </div>
              </div>
              <div class="col-12 col-md-8">
                <table class="relay-history" :aria-label="t('cloud.usage')">
                  <thead>
                    <tr>
                      <th scope="col">{{ t('cloud.month') }}</th>
                      <th scope="col" class="relay-chart" aria-hidden="true"></th>
                      <th scope="col" class="text-blue-3">HTTPS</th>
                      <th scope="col" class="text-purple-3">{{ t('cloud.games') }}</th>
                      <th scope="col">{{ t('cloud.total') }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="row in usage.months" :key="row.month">
                      <th scope="row">
                        <time :datetime="row.month">{{ monthLabel(row.month) }}</time>
                      </th>
                      <td class="relay-chart" aria-hidden="true">
                        <div class="relay-bar">
                          <span
                            class="bg-blue-3"
                            :style="{ width: ((row.https_bytes || 0) / maxBytes) * 100 + '%' }"
                          />
                          <span
                            class="bg-purple-3"
                            :style="{ width: ((row.game_bytes || 0) / maxBytes) * 100 + '%' }"
                          />
                        </div>
                      </td>
                      <td>{{ traffic(row.https_bytes) }}</td>
                      <td>{{ traffic(row.updated ? row.game_bytes : null) }}</td>
                      <td>{{ traffic(row.updated ? row.bytes : null) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
            <div class="text-caption text-grey-5 q-mt-md">
              {{ t('cloud.measurement') }}
            </div>
            <div v-if="!busy && !usage?.collecting" role="status" class="text-warning">
              {{ t('cloud.stale') }}
            </div>
          </q-card-section>
        </q-card>
      </div>
      <div v-if="!inSetup || state.connected" :class="panelClass">
        <q-card dark flat bordered class="full-height">
          <q-card-section>
            <h2 class="text-h6 q-mt-none">
              <q-icon name="mdi-web" class="q-mr-sm" />{{ t('cloud.remote') }}
            </h2>
            <p class="text-grey-5">{{ t('cloud.remoteHint') }}</p>
            <template v-if="state.remote_enabled || (state.gateway && state.host)">
              <q-toggle
                :model-value="!!state.remote_enabled"
                :disable="busy || (paused && !state.remote_enabled)"
                :label="t('cloud.allowRemote')"
                @update:model-value="toggleRemote"
              />
              <div v-if="state.remote_enabled && !paused" class="q-mt-sm">
                <q-chip dense :color="state.remote_online ? 'green-9' : 'grey-8'">{{
                  t('cloud.' + (state.remote_online ? 'online' : 'waiting'))
                }}</q-chip>
                <a
                  v-if="state.host"
                  class="cloud-value text-primary"
                  :href="'https://' + state.host"
                  target="_blank"
                  rel="noopener noreferrer"
                  >{{ state.host }}</a
                >
              </div>
              <div v-if="state.remote_enabled && !inSetup" class="q-mt-md">
                <q-separator class="q-mb-sm" />
                <q-toggle
                  :model-value="state.administration_enabled === true"
                  :disable="
                    busy ||
                    !state.can_manage_administration ||
                    (paused && !state.administration_enabled)
                  "
                  :label="t('cloud.allowAdministration')"
                  @update:model-value="toggleAdministration"
                />
                <p class="text-caption text-grey-5 q-mb-none">
                  {{ t(state.can_manage_administration ? 'cloud.adminHint' : 'cloud.adminLocal') }}
                </p>
              </div>
            </template>
            <p v-else-if="!paused" class="text-grey-5">{{ t('cloud.gateway') }}</p>
          </q-card-section>
          <template v-if="state.connected">
            <q-separator />
            <q-card-section>
              <h2 class="text-h6 q-mt-none">
                <q-icon name="mdi-gamepad-variant" class="q-mr-sm" />{{
                  t('setupGuide.linkGaming')
                }}
              </h2>
              <p class="text-grey-5">{{ t('cloud.priority') }}</p>
              <q-toggle
                :model-value="!!state.relay"
                :disable="busy || (paused && !state.relay)"
                :label="t('cloud.relay')"
                @update:model-value="(v) => load(v ? 'enable' : 'disable')"
              />
            </q-card-section>
          </template>
        </q-card>
      </div>
      <div v-if="!inSetup" class="col-12 col-md-6">
        <LinkBackups :key="state.fingerprint" :state="state" @refresh="load()" />
      </div>
    </div>
  </section>
</template>

<script setup>
import LinkBackups from './LinkBackups.vue'
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useQuasar } from 'quasar'
import { openExternalUrl } from 'src/utils/desktopPlatform'
import { useI18n } from 'vue-i18n'
import { cloudConnection, cloudUsage } from 'src/services/cloudService'
import { relayProjection } from 'src/utils/gameDiagnostics'
import { formatFileSize } from 'src/composables/useMediaFormatters'

const props = defineProps({ inSetup: Boolean })
const panelClass = computed(() => (props.inSetup ? 'col-12' : 'col-12 col-md-6'))
const { t, locale } = useI18n()
const $q = useQuasar()
const state = ref(null)
const usage = ref(null)
const busy = ref(false)
const error = ref('')
const current = computed(() => usage.value?.months?.[0])
const paused = computed(
  () =>
    state.value?.connected && state.value?.relay_allowed === false && !!state.value?.limit_bytes,
)
const traffic = (bytes) => (bytes == null ? '—' : formatFileSize(bytes, { decimal: true }))
const projection = computed(() => relayProjection(usage.value))
const maxBytes = computed(() => Math.max(1, ...(usage.value?.months || []).map((m) => m.bytes)))
const connection = computed(() => {
  if (state.value?.offline || error.value === 'offline') return ['offlineLabel', 'red-9']
  if (!state.value?.configured) return ['unconfigured', 'grey-7']
  if (state.value.connected) {
    if (!props.inSetup && !busy.value && !usage.value?.collecting) return ['limited', 'warning']
    return ['connected', 'green-9']
  }
  return state.value.url ? ['pending', 'warning'] : ['disconnected', 'grey-7']
})
function timestamp(seconds) {
  return seconds
    ? new Date(seconds * 1000).toLocaleString(locale.value, {
        dateStyle: 'medium',
        timeStyle: 'short',
      })
    : '—'
}
function monthLabel(month) {
  return new Date(month + '-01T00:00:00Z').toLocaleDateString(locale.value, {
    timeZone: 'UTC',
    month: 'short',
    year: 'numeric',
  })
}
async function load(action) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    state.value = await cloudConnection(
      action ? { action, approval: action === 'activate' ? state.value.approval : '' } : undefined,
    )
    usage.value =
      !props.inSetup && state.value.connected ? await cloudUsage().catch(() => null) : null
  } catch (e) {
    if (!action) {
      state.value = null
      usage.value = null
    }
    if (action?.startsWith('admin-')) error.value = 'adminFailed'
    else
      error.value =
        action === 'remote-enable' ? 'gateway' : e.response?.status === 409 ? 'linked' : 'offline'
  } finally {
    busy.value = false
  }
}
function toggleRemote(value) {
  if (!value) return load('remote-disable')
  $q.dialog({ title: t('cloud.remote'), message: t('cloud.expose'), cancel: true }).onOk(() =>
    load('remote-enable'),
  )
}
function toggleAdministration(value) {
  if (!state.value?.can_manage_administration) return
  if (!value) return load('admin-disable')
  $q.dialog({
    title: t('cloud.allowAdministration'),
    message: t('cloud.confirmAdministration'),
    cancel: true,
    ok: { label: t('cloud.allowAdministration'), noCaps: true },
  }).onOk(() => load('admin-enable'))
}
function unlink() {
  $q.dialog({ title: t('cloud.unlink'), message: t('cloud.unlinkHint'), cancel: true }).onOk(() =>
    load('disconnect'),
  )
}
let timer
function resume() {
  if (!document.hidden && (state.value?.url || (!props.inSetup && state.value?.connected))) {
    void load()
  }
}
onMounted(() => {
  void load()
  timer = setInterval(() => {
    const pending = state.value?.url && !state.value?.approval
    if (!document.hidden && (pending || (!props.inSetup && state.value?.connected))) void load()
  }, 15000)
  window.addEventListener('focus', resume)
  document.addEventListener('visibilitychange', resume)
})
onUnmounted(() => {
  clearInterval(timer)
  window.removeEventListener('focus', resume)
  document.removeEventListener('visibilitychange', resume)
})
</script>

<style scoped>
.cloud-data {
  display: grid;
  gap: 8px 16px;
  align-items: center;
  grid-template-columns: auto minmax(0, 1fr);
}
.cloud-data dt {
  color: var(--q-grey-5, #bdbdbd);
}
.cloud-data dd {
  margin: 0;
  text-align: right;
}
.cloud-value,
.cloud-data dd {
  overflow-wrap: anywhere;
}
.relay-history {
  width: 100%;
  border-collapse: collapse;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.relay-history th,
.relay-history td {
  padding: 5px 0 5px 10px;
}
.relay-history th {
  font-weight: 500;
  color: #bdbdbd;
}
.relay-history th:first-child {
  text-align: left;
  padding-left: 0;
}
.relay-chart {
  width: 32%;
}
.relay-bar {
  display: flex;
  height: 7px;
  overflow: hidden;
  border-radius: 4px;
  background: #ffffff19;
}
@media (max-width: 599px) {
  .relay-chart {
    display: none;
  }
  .relay-history {
    font-size: 12px;
  }
  .relay-history th,
  .relay-history td {
    padding-left: 4px;
  }
}
@media (max-width: 420px) {
  .cloud-data {
    grid-template-columns: 1fr;
    gap: 2px;
  }
  .cloud-data dd {
    text-align: left;
    margin-bottom: 8px;
  }
}
</style>
