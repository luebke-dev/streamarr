<template>
  <div class="internal-downloaders">
    <div class="row items-center justify-between q-mb-sm">
      <h3 class="text-h6 q-ma-none">{{ t('setupGuide.internalServices') }}</h3>
      <q-btn
        flat
        no-caps
        icon="mdi-refresh"
        :label="t('setupGuide.recheck')"
        :loading="loading"
        :disable="busy"
        @click="refresh"
      />
    </div>
    <p v-if="error" class="text-negative" role="alert">{{ t('setupGuide.failed') }}</p>
    <q-list dark separator>
      <q-item v-for="service in services" :key="service.type" class="q-px-none">
        <q-item-section avatar>
          <q-icon
            :name="service.detected ? 'mdi-check-circle-outline' : 'mdi-circle-outline'"
            :color="service.ready ? 'positive' : service.detected ? 'warning' : 'grey-6'"
          />
        </q-item-section>
        <q-item-section>
          <q-item-label>{{ service.label }}</q-item-label>
          <q-item-label caption class="text-grey-5">{{ status(service) }}</q-item-label>
        </q-item-section>
        <q-item-section side v-if="service.detected && !configured(service) && service.ready">
          <q-btn outline no-caps :label="t('setupGuide.adopt')" @click="emit('adopt', service)" />
        </q-item-section>
      </q-item>
    </q-list>
    <q-expansion-item
      dark
      icon="mdi-server-network"
      :label="t('setupGuide.provider')"
      :caption="providerStatus"
      class="provider"
      @hide="reset"
      :disable="!available"
    >
      <q-form v-if="available" class="q-gutter-y-md q-pa-md" @submit="save">
        <p class="text-grey-5">{{ t('setupGuide.providerHint') }}</p>
        <q-input
          dark
          outlined
          dense
          v-model.trim="form.host"
          label="NNTP Host"
          placeholder="news.example.org"
          required
          maxlength="253"
          pattern="[a-zA-Z0-9][a-zA-Z0-9.\-]*"
        />
        <div class="row items-center q-col-gutter-md">
          <q-input
            dark
            outlined
            dense
            class="col"
            type="number"
            v-model.number="form.port"
            label="Port"
            required
            min="1"
            max="65535"
          />
          <q-toggle dark :model-value="form.tls" label="TLS" @update:model-value="changeTls" />
        </div>
        <p v-if="!form.tls" class="text-warning">{{ t('setupGuide.plaintext') }}</p>
        <q-input
          dark
          outlined
          dense
          v-model.trim="form.username"
          :label="t('setupGuide.username')"
          autocomplete="off"
          required
          maxlength="256"
        />
        <q-input
          dark
          outlined
          dense
          v-model="form.password"
          :label="t('installPage.password')"
          type="password"
          maxlength="1024"
          autocomplete="new-password"
          :required="needsPassword"
          :hint="needsPassword ? '' : t('setupGuide.keepPassword')"
        />
        <q-input
          dark
          outlined
          dense
          type="number"
          v-model.number="form.connections"
          :label="t('setupGuide.connections')"
          required
          min="1"
          max="200"
        />
        <q-expansion-item dark dense :label="t('setupGuide.advancedUsenet')" icon="mdi-tune">
          <div class="row q-col-gutter-md q-py-md">
            <q-input
              v-for="key in ['pipeline_requests', 'max_concurrent_jobs']"
              :key="key"
              v-model.number="form[key]"
              class="col-12 col-sm-6"
              dark
              outlined
              dense
              type="number"
              min="1"
              max="16"
              step="1"
              required
              :label="t('setupGuide.' + key)"
            />
          </div>
          <q-toggle dark dense v-model="form.direct_unpack" :label="t('setupGuide.directUnpack')" />
          <p class="text-caption text-grey-5 q-mt-sm">{{ t('setupGuide.advancedUsenetHint') }}</p>
        </q-expansion-item>
        <p v-if="saveFailed" role="alert" class="text-negative">{{ t('setupGuide.failed') }}</p>
        <q-btn
          no-caps
          unelevated
          color="primary"
          type="submit"
          :loading="busy"
          :disable="loading"
          :label="t('common.save')"
        />
      </q-form>
    </q-expansion-item>
  </div>
</template>
<script setup>
import { computed, ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import {
  discoverInternalDownloaders,
  getUsenetProvider,
  saveUsenetProvider,
} from 'src/services/acquisitionAdminService'

const props = defineProps({ downloaders: { type: Array, required: true } })
const emit = defineEmits(['adopt'])
const { t } = useI18n()
const q = useQuasar()
const services = ref([])
const loading = ref(false),
  error = ref(false),
  available = ref(false),
  saved = ref(null),
  form = ref({}),
  busy = ref(false),
  saveFailed = ref(false)
const providerStatus = computed(() =>
  t(
    'setupGuide.' +
      (!available.value ? 'providerUnavailable' : saved.value ? 'providerSaved' : 'providerSetup'),
  ),
)
const needsPassword = computed(
  () =>
    !saved.value ||
    ['host', 'port', 'tls', 'username'].some((k) => form.value[k] !== saved.value[k]),
)
function reset() {
  form.value = {
    host: '',
    port: 563,
    tls: true,
    username: '',
    connections: 10,
    pipeline_requests: 1,
    max_concurrent_jobs: 1,
    direct_unpack: false,
    ...saved.value,
    password: '',
  }
  saveFailed.value = false
}
function changeTls(tls) {
  if (form.value.port === (tls ? 119 : 563)) form.value.port = tls ? 563 : 119
  form.value.tls = tls
}
function configured(service) {
  return props.downloaders.some(
    (d) => d.type === service.type && (d.host || '').replace(/\/+$/, '') === service.host,
  )
}
function status(s) {
  if (!s.detected) return t('setupGuide.serviceUnavailable')
  if (!s.ready) return t('setupGuide.providerSetup')
  return t(configured(s) ? 'setupGuide.connected' : 'setupGuide.detected')
}
async function discover() {
  error.value = false
  try {
    services.value = await discoverInternalDownloaders()
  } catch {
    services.value = []
    error.value = true
  }
}
async function loadProvider() {
  try {
    saved.value = await getUsenetProvider()
    available.value = true
    reset()
  } catch {
    available.value = false
  }
}
async function refresh() {
  if (loading.value || busy.value) return
  loading.value = true
  try {
    await Promise.all([discover(), loadProvider()])
  } finally {
    loading.value = false
  }
}
async function save() {
  if (busy.value || loading.value || !available.value) return
  busy.value = true
  saveFailed.value = false
  try {
    saved.value = await saveUsenetProvider({ ...form.value })
    reset()
    q.notify({ type: 'positive', message: t('setupGuide.providerSaved') })
    await discover()
  } catch {
    saveFailed.value = true
  } finally {
    busy.value = false
  }
}
onMounted(refresh)
</script>
<style scoped>
.provider {
  border: 1px solid #ffffff24;
  border-radius: 12px;
}
.q-item__section--avatar {
  min-width: 36px;
}
.q-item__label {
  overflow-wrap: anywhere;
}
</style>
