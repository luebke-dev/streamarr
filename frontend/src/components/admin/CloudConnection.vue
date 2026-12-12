<template>
  <q-card v-if="state?.configured || error" flat bordered dark class="q-mb-md">
    <q-card-section>
      <div class="row items-center q-gutter-sm">
        <q-icon name="mdi-cloud-outline" size="24px" />
        <span class="text-h6">Streamarr Cloud</span>
        <q-space />
        <q-btn
          flat
          round
          icon="mdi-refresh"
          :aria-label="t('cloud.refresh')"
          :loading="busy"
          @click="load()"
        />
      </div>
      <div v-if="error || state?.offline" role="alert" class="text-warning q-mt-sm">
        {{ t('cloud.' + (error || 'offline')) }}
      </div>
      <template v-if="state?.connected">
        <q-toggle
          :model-value="state.relay"
          :disable="busy"
          :label="t('cloud.relay')"
          @update:model-value="(v) => load(v ? 'enable' : 'disable')"
        />
        <div class="text-caption text-grey-5">{{ t('cloud.priority') }}</div>
        <q-separator class="q-my-md" />
        <div class="text-subtitle2">{{ t('cloud.usage') }}</div>
        <div v-if="usage?.months?.length" class="row q-col-gutter-md q-my-xs">
          <div v-for="(row, i) in usage.months" :key="row.month" class="col-4 col-sm-2">
            <div class="text-caption text-grey-5">{{ row.month }}</div>
            <div :class="i === 0 ? 'text-weight-bold' : ''">
              {{ row.updated ? formatFileSize(row.bytes) : '—' }}
            </div>
            <q-linear-progress rounded :value="row.bytes / maxBytes" class="q-mt-xs" />
          </div>
        </div>
        <div class="text-caption text-grey-5">{{ t('cloud.measurement') }}</div>
        <div v-if="!busy && !usage?.collecting" class="text-warning">{{ t('cloud.stale') }}</div>
      </template>
      <template v-else-if="state?.configured && !state.offline">
        <p class="text-grey-5">{{ t('cloud.intro') }}</p>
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
            :href="state.url"
            target="_blank"
            rel="noopener noreferrer"
            color="primary"
            no-caps
            icon-right="mdi-open-in-new"
            :label="t('cloud.login')"
          />
        </template>
      </template>
      <q-btn
        v-if="state?.fingerprint"
        flat
        no-caps
        :disable="busy"
        class="q-mt-sm"
        :label="t('cloud.unlink')"
        @click="unlink"
      />
    </q-card-section>
  </q-card>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { cloudConnection, cloudUsage } from 'src/services/gameRuntimesService'
import { formatFileSize } from 'src/composables/useMediaFormatters'

const { t } = useI18n()
const $q = useQuasar()
const state = ref(null)
const usage = ref(null)
const busy = ref(false)
const error = ref('')
const maxBytes = computed(() => Math.max(1, ...(usage.value?.months || []).map((m) => m.bytes)))
async function load(action) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    state.value = await cloudConnection(
      action ? { action, approval: action === 'activate' ? state.value.approval : '' } : undefined,
    )
    usage.value = state.value.connected ? await cloudUsage().catch(() => null) : null
  } catch (e) {
    error.value = { 409: 'linked', 507: 'full' }[e.response?.status] || 'offline'
  } finally {
    busy.value = false
  }
}
function unlink() {
  $q.dialog({ title: t('cloud.unlink'), message: t('cloud.unlinkHint'), cancel: true }).onOk(() =>
    load('disconnect'),
  )
}
function resume() {
  if (state.value?.url && !state.value.connected) void load()
}
onMounted(() => {
  void load()
  window.addEventListener('focus', resume)
})
onUnmounted(() => window.removeEventListener('focus', resume))
</script>
