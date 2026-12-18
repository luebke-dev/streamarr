<template>
  <div>
    <div class="row items-center justify-between q-mb-sm">
      <h3 class="text-h6 q-ma-none">{{ t('adminIndexers.title') }}</h3>
      <q-btn
        outline
        no-caps
        icon="mdi-plus"
        :label="t('adminIndexers.addIndexer')"
        @click="indexer = {}"
      />
    </div>
    <q-list dark separator>
      <q-item v-for="row in indexers" :key="row.guid" clickable @click="indexer = row">
        <q-item-section>{{ row.label }}</q-item-section>
        <q-item-section side>{{ row.type }}</q-item-section>
        <q-item-section side><q-icon name="mdi-pencil-outline" /></q-item-section>
      </q-item>
    </q-list>
    <q-dialog :model-value="!!indexer" persistent>
      <q-card dark class="indexer-editor">
        <IndexerFormPage v-if="indexer" embedded :indexer-id="indexer.guid" @close="closeIndexer" />
      </q-card>
    </q-dialog>
    <q-separator dark class="q-my-lg" />
    <div class="row items-center justify-between q-mb-sm">
      <h3 class="text-h6 q-ma-none">{{ t('adminDownloaders.title') }}</h3>
      <q-btn
        flat
        no-caps
        icon="mdi-refresh"
        :label="t('setupGuide.recheck')"
        :loading="loading"
        @click="load"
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
          <q-btn outline no-caps :label="t('setupGuide.adopt')" @click="editor.open(service)" />
        </q-item-section>
      </q-item>
      <q-item v-for="row in downloaders" :key="row.guid" clickable @click="editor.open(row)">
        <q-item-section
          ><q-item-label>{{ row.label }}</q-item-label
          ><q-item-label caption class="text-grey-5">{{ row.host }}</q-item-label></q-item-section
        >
        <q-item-section side><q-icon name="mdi-pencil-outline" /></q-item-section>
      </q-item>
    </q-list>
    <q-btn
      outline
      no-caps
      class="q-my-md"
      icon="mdi-plus"
      :label="t('adminDownloaders.addDownloader')"
      @click="editor.open()"
    />
    <DownloaderDialog ref="editor" @saved="load" />
    <q-expansion-item
      dark
      icon="mdi-server-network"
      :label="t('setupGuide.provider')"
      :caption="providerStatus"
      class="provider"
      @hide="reset"
    >
      <q-form v-if="available" class="q-gutter-y-md q-pa-sm" @submit="save">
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
        <p v-if="saveFailed" role="alert" class="text-negative">{{ t('setupGuide.failed') }}</p>
        <q-btn
          no-caps
          unelevated
          color="primary"
          type="submit"
          :loading="busy"
          :label="t('common.save')"
        />
      </q-form>
    </q-expansion-item>
    <q-separator dark class="q-my-lg" />
  </div>
</template>
<script setup>
import { computed, ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import {
  listIndexers,
  listDownloaders,
  discoverInternalDownloaders,
  getUsenetProvider,
  saveUsenetProvider,
} from 'src/services/acquisitionAdminService'
import DownloaderDialog from './DownloaderDialog.vue'
import IndexerFormPage from 'src/pages/admin/IndexerFormPage.vue'
const { t } = useI18n()
const q = useQuasar()
const indexer = ref(null),
  editor = ref(null),
  indexers = ref([]),
  downloaders = ref([]),
  services = ref([])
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
  return downloaders.value.some(
    (d) => d.type === service.type && d.host.replace(/\/+$/, '') === service.host,
  )
}
function status(s) {
  if (!s.detected) return t('setupGuide.profileMissing', { profile: s.profile })
  if (!s.ready)
    return t(s.type === 'spotdl' ? 'setupGuide.signInRequired' : 'setupGuide.providerSetup')
  return t(configured(s) ? 'setupGuide.connected' : 'setupGuide.detected')
}
function closeIndexer() {
  indexer.value = null
  load()
}
async function load() {
  if (loading.value) return
  loading.value = true
  error.value = false
  try {
    const [i, d, s] = await Promise.all([
      listIndexers(),
      listDownloaders(),
      discoverInternalDownloaders(),
    ])
    indexers.value = i
    downloaders.value = d
    services.value = s
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}
async function save() {
  if (busy.value) return
  busy.value = true
  saveFailed.value = false
  try {
    saved.value = await saveUsenetProvider({ ...form.value })
    reset()
    q.notify({ type: 'positive', message: t('setupGuide.providerSaved') })
    await load()
  } catch {
    saveFailed.value = true
  } finally {
    busy.value = false
  }
}
onMounted(async () => {
  load()
  try {
    saved.value = await getUsenetProvider()
    reset()
    available.value = true
  } catch {
    available.value = false
  }
})
</script>
<style scoped>
.indexer-editor {
  width: 760px;
  max-width: 95vw;
}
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
