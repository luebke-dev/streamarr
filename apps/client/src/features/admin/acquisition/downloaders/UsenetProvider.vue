<template>
  <q-expansion-item
    dark
    v-model="expanded"
    class="provider"
    :inert="disabled"
    :label="t('setupGuide.provider')"
    :caption="summary"
    icon="mdi-server-network"
  >
    <q-linear-progress v-if="loading" indeterminate />
    <div v-else-if="!available" class="provider-alert" role="alert">
      <span>{{ t('setupGuide.providerUnavailable') }}</span>
    </div>
    <div v-else class="provider-form">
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
          :required="changed"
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
            :required="changed"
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
          :required="changed"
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
          :required="changed && needsPassword"
          :hint="passwordHint"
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
        :required="changed"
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
              :required="changed"
              :label="t('setupGuide.' + key)"
            />
          </div>
          <q-toggle dark dense v-model="form.direct_unpack" :label="t('setupGuide.directUnpack')" />
          <p>{{ t('setupGuide.advancedUsenetHint') }}</p>
        </div>
      </q-expansion-item>
      <p v-if="saveFailed" role="alert" class="text-negative">
        {{ t('setupGuide.providerError') }}
      </p>
    </div>
  </q-expansion-item>
</template>
<script setup>
import { computed, ref } from 'vue'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { useI18n } from 'vue-i18n'
import {
  getUsenetProvider,
  saveUsenetProvider,
} from 'src/features/admin/acquisition/acquisitionAdminService'

defineProps({ disabled: Boolean })
const { t } = useI18n()
const expanded = ref(false)
const loading = ref(false)
const available = ref(false)
const saved = ref(null)
const form = ref({})
const saveFailed = ref(false)
const defaults = {
  host: '',
  port: 563,
  tls: true,
  username: '',
  connections: 10,
  pipeline_requests: 1,
  max_concurrent_jobs: 1,
  direct_unpack: false,
}
const baseline = computed(() => ({ ...defaults, ...saved.value }))
const changed = computed(
  () =>
    available.value &&
    (!!form.value.password ||
      Object.keys(defaults).some((key) => form.value[key] !== baseline.value[key])),
)
const needsPassword = computed(
  () =>
    !saved.value ||
    ['host', 'port', 'tls', 'username'].some((k) => form.value[k] !== saved.value[k]),
)
const passwordHint = computed(() => {
  if (!saved.value) return undefined
  return t(needsPassword.value ? 'setupGuide.providerPassword' : 'setupGuide.keepPassword')
})
const summary = computed(() => {
  if (loading.value) return ''
  if (!available.value) return t('setupGuide.providerUnavailable')
  if (changed.value) return t('setupGuide.providerChanged')
  return saved.value ? t('setupGuide.connected') : ''
})
const ready = computed(() => {
  if (loading.value) return false
  if (!changed.value) return true
  return !!(form.value.host && form.value.username && (!needsPassword.value || form.value.password))
})
function reset(settings) {
  saved.value = settings
  form.value = { ...baseline.value, password: '' }
  saveFailed.value = false
}
function changeTls(tls) {
  if (form.value.port === (tls ? 119 : 563)) form.value.port = tls ? 563 : 119
  form.value.tls = tls
}

async function refresh() {
  if (loading.value || available.value) return
  loading.value = true
  try {
    reset(await getUsenetProvider())
    available.value = true
    expanded.value = !saved.value
  } catch {
    expanded.value = true
  } finally {
    loading.value = false
  }
}
async function apply() {
  if (!changed.value || !ready.value) return false
  saveFailed.value = false
  try {
    const { password, ...settings } = form.value
    if (password) settings.password = password
    reset(await saveUsenetProvider(settings))
    return true
  } catch {
    expanded.value = true
    saveFailed.value = true
    return false
  }
}

usePageRefresh(refresh, 15000, { immediate: true, enabled: () => !available.value })
defineExpose({ changed, ready, apply })
</script>
<style scoped lang="scss">
.provider {
  container: nntp / inline-size;
  border-top: 1px solid #ffffff20;
  :deep(> .q-expansion-item__container > .q-item) {
    min-height: 48px;
    padding: 10px 0 0;
    font-weight: 550;
    font-size: 15px;
    .q-item__section--avatar {
      min-width: 27px;
      padding-right: 8px;
      .q-icon {
        font-size: 19px;
      }
    }
    .q-item__label--caption {
      color: #b8bdc6;
      font-weight: 400;
    }
  }
}
.provider-alert {
  padding-top: 8px;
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
  padding-top: 12px;
  p {
    margin: 0;
    color: #b3b7be;
    font-size: 13px;
    line-height: 1.5;
  }
  :deep(.q-field--outlined .q-field__control:before) {
    border-color: #ffffff47;
  }
  :deep(.q-field__bottom) {
    color: #a7acb6;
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
@container nntp (min-width: 460px) {
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .connections {
    width: calc(50% - 9px);
  }
}
</style>
