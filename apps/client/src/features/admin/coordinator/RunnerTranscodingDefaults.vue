<template>
  <section class="admin-card defaults">
    <q-banner v-if="loadError" dark class="bg-transparent text-warning" role="alert">
      {{ t('transcoding.loadError') }}
    </q-banner>
    <q-skeleton v-else-if="!settings" dark type="rect" height="70px" />
    <q-expansion-item
      v-else
      v-model="open"
      dark
      :disable="disabled"
      :label="t('transcoding.defaults')"
      icon="mdi-tune-variant"
      :caption="summary"
      header-class="defaults-header"
    >
      <q-form class="defaults-form" @submit.prevent="save">
        <fieldset :disabled="saving" :inert="saving">
          <div class="global-fields">
            <q-toggle dark dense v-model="draft.enabled" :label="t('transcoding.enable')" />
            <q-input
              v-model.number="draft.max_concurrent_transcodes"
              type="number"
              min="0"
              step="1"
              inputmode="numeric"
              dark
              dense
              outlined
              hide-bottom-space
              :label="t('transcoding.total')"
              :hint="t('transcoding.totalHint')"
            />
          </div>
          <TranscodingOptions v-model="draft">
            <template #bitrates>
              <div class="global-fields rates">
                <q-select
                  v-model="draft.default_video_bitrate"
                  dark
                  outlined
                  dense
                  stack-label
                  emit-value
                  map-options
                  hide-bottom-space
                  :label="t('transcoding.videoRate')"
                  :options="[
                    { label: t('transcoding.automaticBitrate'), value: null },
                    ...videoRates,
                  ]"
                />
                <q-select
                  v-model="draft.default_audio_bitrate"
                  dark
                  outlined
                  dense
                  emit-value
                  map-options
                  hide-bottom-space
                  :label="t('transcoding.audioRate')"
                  :options="audioRates"
                />
              </div>
            </template>
          </TranscodingOptions>
          <div class="global-fields">
            <q-toggle
              dark
              dense
              v-model="draft.prefer_compatible_codecs"
              :label="t('transcoding.compatible')"
            />
            <q-input
              v-model.number="draft.trickplay_cache_max_gb"
              dark
              outlined
              dense
              type="number"
              min="0"
              max="1000"
              step="any"
              suffix="GB"
              :label="t('transcoding.cache')"
              :hint="t('transcoding.cacheHint')"
            />
          </div>
        </fieldset>
        <div v-if="hasChanges" class="save-bar">
          <span :class="error && 'text-warning'" role="status">{{
            error || t('hosts.unsaved')
          }}</span>
          <q-btn flat no-caps :disable="saving" :label="t('common.cancel')" @click="reset" />
          <q-btn
            type="submit"
            color="primary"
            unelevated
            no-caps
            :label="t('common.save')"
            :disable="!valid"
            :loading="saving"
          />
        </div>
      </q-form>
    </q-expansion-item>
  </section>
</template>

<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  getTranscodingSettings,
  saveTranscodingSettings,
} from 'src/features/admin/libraries/libraryAdminService'
import TranscodingOptions from './TranscodingOptions.vue'
import { formatSummary, validTuning } from './transcoding'

const props = defineProps({ disabled: Boolean, initiallyOpen: Boolean })
const emit = defineEmits(['saved'])
const { t } = useI18n()
const settings = ref(null)
const draft = ref(null)
const open = ref(props.initiallyOpen)
const saving = ref(false)
const loading = ref(false)
const loadError = ref(false)
const error = ref('')
const rates = (values) => values.map((value) => ({ value: value + 'k', label: value + ' kbps' }))
const videoRates = [1, 2, 2.5, 4, 5, 6, 8, 12, 16, 20, 30, 45].map((rate) => ({
  value: rate * 1000 + 'k',
  label: rate + ' Mbit/s',
}))
const audioRates = rates([96, 128, 192, 256, 320])
const changed = computed(() =>
  Object.entries(draft.value || {}).filter(
    ([key, value]) => JSON.stringify(settings.value[key]) !== JSON.stringify(value),
  ),
)
const hasChanges = computed(() => changed.value.length > 0)
const valid = computed(() => {
  const values = draft.value
  return (
    validTuning(values, false) &&
    Number.isInteger(values.max_concurrent_transcodes) &&
    values.max_concurrent_transcodes >= 0 &&
    Number.isFinite(values.trickplay_cache_max_gb) &&
    values.trickplay_cache_max_gb >= 0 &&
    values.trickplay_cache_max_gb <= 1000
  )
})
const summary = computed(() => {
  if (hasChanges.value) return t('hosts.unsaved')
  if (!settings.value.enabled) return t('transcoding.off')
  return formatSummary(settings.value, null, t('transcoding.none'))
})
watch(hasChanges, (dirty) => {
  if (!dirty) error.value = ''
})

function reset() {
  draft.value = { ...settings.value }
  error.value = ''
}

async function load() {
  if (saving.value || loading.value || hasChanges.value) return
  loading.value = true
  loadError.value = false
  try {
    const data = await getTranscodingSettings()
    settings.value = {
      ...data,
      max_resolution: data.max_resolution === '2160p' ? '4k' : data.max_resolution,
    }
    reset()
  } catch {
    settings.value = null
    draft.value = null
    loadError.value = true
  } finally {
    loading.value = false
  }
}

async function save() {
  if (saving.value || loading.value || !valid.value || !hasChanges.value) return
  saving.value = true
  error.value = ''
  try {
    settings.value = await saveTranscodingSettings(Object.fromEntries(changed.value))
    reset()
    emit('saved')
  } catch (e) {
    error.value = t(e.response?.status === 422 ? 'transcoding.invalid' : 'hosts.saveError')
  } finally {
    saving.value = false
  }
}
defineExpose({ load, settings, hasChanges, saving })
usePageRefresh(load, 15000, { enabled: () => loadError.value && !hasChanges.value })
</script>

<style scoped lang="scss">
.defaults {
  overflow: clip;
  :deep(.defaults-header) {
    min-height: 68px;
    padding: 14px var(--space);
    .q-item__section--avatar {
      min-width: 0;
      color: var(--muted);
    }
    .q-item__label:not(.q-item__label--caption) {
      font-weight: 550;
      font-size: 15px;
    }
    .q-item__label--caption {
      color: var(--muted);
      overflow-wrap: anywhere;
    }
  }
}
.defaults-form {
  border-top: 1px solid var(--line);
  fieldset {
    display: grid;
    gap: 22px;
    border: 0;
    min-width: 0;
    padding: var(--space);
    margin: 0;
  }
}
.global-fields {
  display: grid;
  align-items: start;
  gap: 18px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr));
  > * {
    min-width: 0;
  }
  .q-toggle {
    min-height: 39px;
  }
  &.rates {
    margin-top: 16px;
  }
}
</style>
