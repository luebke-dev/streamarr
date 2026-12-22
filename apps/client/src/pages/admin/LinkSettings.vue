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
                v-if="['pilot', 'monthly', 'yearly', 'inactive'].includes(state.plan)"
                class="text-grey-5"
              >
                {{ t('cloud.' + state.plan) }}
              </div>
              <q-btn
                v-if="!inSetup && state.endpoint"
                class="q-mt-sm q-mr-sm"
                outline
                no-caps
                icon-right="mdi-open-in-new"
                :label="t('cloud.manageAccount')"
                @click="openExternalUrl(state.endpoint + '/account')"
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
              <div v-if="state.endpoint" class="text-caption text-grey-5 cloud-value q-mb-sm">
                {{ state.endpoint }}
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
      <div v-if="state.connected" class="col-12">
        <q-card dark flat bordered>
          <q-card-section>
            <div class="row items-center justify-between q-gutter-sm">
              <h2 class="text-h6 q-mb-none">
                <q-icon
                  :name="inSetup ? 'mdi-gamepad-variant' : 'mdi-chart-bar'"
                  class="q-mr-sm"
                />{{ t(inSetup ? 'setupGuide.linkGaming' : 'cloud.usage') }}
              </h2>
              <q-toggle
                :model-value="state.relay"
                :disable="busy || (state.plan === 'inactive' && !state.relay)"
                :label="t('cloud.relay')"
                @update:model-value="(v) => load(v ? 'enable' : 'disable')"
              />
            </div>
            <p class="text-grey-5">{{ t('cloud.priority') }}</p>
            <div v-if="usage?.months?.length" class="row q-col-gutter-lg items-center">
              <div class="col-12 col-sm-4">
                <div class="text-grey-5">{{ t('cloud.current') }}</div>
                <div class="text-h4">
                  {{ usage.months[0].updated ? formatFileSize(usage.months[0].bytes) : '—' }}
                </div>
                <div v-if="projection != null" class="text-body2 q-my-xs">
                  {{ t('cloud.projection', { amount: formatFileSize(projection) }) }}
                </div>
                <div class="text-caption text-grey-5">
                  {{ t('cloud.lastUsage') }} {{ timestamp(usage.months[0].updated) }}
                </div>
              </div>
              <div class="col-12 col-sm-8">
                <div v-for="row in usage.months" :key="row.month" class="month-row q-py-xs">
                  <time :datetime="row.month">{{ monthLabel(row.month) }}</time>
                  <q-linear-progress rounded size="8px" :value="row.bytes / maxBytes" />
                  <span class="text-right">{{
                    row.updated ? formatFileSize(row.bytes) : '—'
                  }}</span>
                </div>
              </div>
            </div>
            <div v-if="!inSetup" class="text-caption text-grey-5 q-mt-md">
              {{ t('cloud.measurement') }}
            </div>
            <div v-if="!inSetup && !busy && !usage?.collecting" role="status" class="text-warning">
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
                :disable="busy"
                :label="t('cloud.allowRemote')"
                @update:model-value="toggleRemote"
              />
              <div v-if="state.remote_enabled" class="q-mt-sm">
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
            </template>
            <p v-else class="text-grey-5">{{ t('cloud.gateway') }}</p>
          </q-card-section>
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
.cloud-data,
.month-row {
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
.month-row {
  grid-template-columns: 6rem 1fr 6rem;
  font-variant-numeric: tabular-nums;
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
  .month-row {
    gap: 4px;
    grid-template-columns: 5.25rem 1fr 5.25rem;
    font-size: 12px;
  }
}
</style>
