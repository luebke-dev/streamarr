<template>
  <div class="provider">
    <q-linear-progress v-if="loading" indeterminate />
    <div v-else-if="!available" class="provider-alert" role="alert">
      <span>{{ t('setupGuide.providerUnavailable') }}</span>
      <q-btn flat no-caps icon="mdi-refresh" :label="t('setupGuide.recheck')" @click="refresh" />
    </div>
    <q-form v-else class="provider-form" @submit="save">
      <p>{{ t('setupGuide.providerHint') }}</p>
      <div class="fields">
        <q-input
          dark
          outlined
          dense
          v-model.trim="form.host"
          :label="t('adminDownloaders.nntpHost')"
          placeholder="news.example.org"
          autocapitalize="off"
          spellcheck="false"
          required
          maxlength="253"
          pattern="[a-zA-Z0-9][a-zA-Z0-9.\-]*"
        />
        <div class="connection">
          <q-input
            dark
            outlined
            dense
            type="number"
            inputmode="numeric"
            v-model.number="form.port"
            label="Port"
            required
            min="1"
            max="65535"
          />
          <q-toggle
            dark
            dense
            :model-value="form.tls"
            label="TLS"
            @update:model-value="changeTls"
          />
        </div>
      </div>
      <p v-if="!form.tls" class="text-warning" role="status">{{ t('setupGuide.plaintext') }}</p>
      <div class="fields">
        <q-input
          dark
          outlined
          dense
          v-model.trim="form.username"
          :label="t('setupGuide.username')"
          autocapitalize="off"
          spellcheck="false"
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
          :hint="needsPassword ? undefined : t('setupGuide.keepPassword')"
        />
      </div>
      <q-input
        dark
        outlined
        dense
        class="connections"
        type="number"
        inputmode="numeric"
        v-model.number="form.connections"
        :label="t('setupGuide.connections')"
        required
        min="1"
        max="200"
      />
      <q-expansion-item
        dark
        dense
        :label="t('setupGuide.advancedUsenet')"
        icon="mdi-tune"
        class="advanced"
      >
        <div class="extra">
          <div class="fields">
            <q-input
              v-for="key in ['pipeline_requests', 'max_concurrent_jobs']"
              :key="key"
              v-model.number="form[key]"
              dark
              outlined
              dense
              type="number"
              inputmode="numeric"
              min="1"
              max="16"
              step="1"
              required
              :label="t('setupGuide.' + key)"
            />
          </div>
          <q-toggle dark dense v-model="form.direct_unpack" :label="t('setupGuide.directUnpack')" />
          <p>{{ t('setupGuide.advancedUsenetHint') }}</p>
        </div>
      </q-expansion-item>
      <p v-if="saveFailed" role="alert" class="text-negative">{{ t('setupGuide.failed') }}</p>
      <div class="form-actions">
        <q-btn flat no-caps :disable="busy" :label="t('common.cancel')" @click="$emit('close')" />
        <q-btn
          no-caps
          unelevated
          color="primary"
          type="submit"
          :loading="busy"
          :disable="loading"
          :label="t('common.save')"
        />
      </div>
    </q-form>
  </div>
</template>
<script setup>
import { computed, ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { getUsenetProvider, saveUsenetProvider } from 'src/services/acquisitionAdminService'

const emit = defineEmits(['saved', 'close'])
const { t } = useI18n()
const q = useQuasar()
const loading = ref(false)
const available = ref(false)
const saved = ref(null)
const form = ref({})
const busy = ref(false)
const saveFailed = ref(false)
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

async function refresh() {
  if (loading.value || busy.value) return
  loading.value = true
  try {
    saved.value = await getUsenetProvider()
    available.value = true
    reset()
  } catch {
    available.value = false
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
    emit('saved')
    emit('close')
  } catch {
    saveFailed.value = true
  } finally {
    busy.value = false
  }
}

onMounted(refresh)
</script>
<style scoped lang="scss">
.provider {
  container: nntp / inline-size;
}
.provider-alert {
  padding: 0 var(--inset) 12px;
  color: #e7bc6c;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.provider-form,
.fields,
.extra {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}
.provider-form {
  padding: 4px var(--inset) var(--inset);
  p {
    margin: 0;
    color: #b3b7be;
    font-size: 13px;
    line-height: 1.5;
  }
  :deep(.q-field__control) {
    border-radius: 9px;
  }
  :deep(.q-field--outlined .q-field__control:before) {
    border-color: #ffffff47;
  }
  :deep(.q-field__bottom) {
    padding: 6px 2px 0;
    color: #a7acb6;
    position: static;
  }
  :deep(.q-field--with-bottom) {
    padding-bottom: 0;
  }
}
.connection {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 18px;
  .q-toggle {
    min-height: 40px;
  }
}
.advanced {
  border-block: 1px solid var(--admin-line, #ffffff15);
  :deep(.q-item) {
    padding: 10px 0;
    min-height: 48px;
  }
}
.extra {
  padding: 10px 0 16px;
}
.form-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  flex-wrap: wrap;
  .q-btn {
    min-height: 40px;
    border-radius: 9px;
  }
}
@container nntp (min-width: 560px) {
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .connections {
    width: calc(50% - 9px);
  }
}
</style>
