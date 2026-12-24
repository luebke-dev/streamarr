<template>
  <q-linear-progress v-if="loading" indeterminate :aria-label="label" />
  <q-banner v-else-if="error" rounded class="bg-grey-10 text-warning" role="alert">
    {{ t('adminSettings.errors.loadFailed') }}
  </q-banner>
  <q-form v-else-if="values" class="settings-form" @submit.prevent="submit">
    <slot :values="values" :saving="saving" />
    <div class="form-actions">
      <q-btn
        type="submit"
        unelevated
        no-caps
        color="primary"
        icon="mdi-check"
        :label="label"
        :loading="saving"
      />
    </div>
  </q-form>
</template>

<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'

const props = defineProps({
  load: { type: Function, required: true },
  save: { type: Function, required: true },
  label: { type: String, required: true },
})
const { t } = useI18n()
const $q = useQuasar()
const { data: values, error, loading, refresh } = useAsyncResource(props.load, { immediate: true })
const saving = ref(false)
async function submit() {
  if (saving.value || !values.value || loading.value || error.value) return
  saving.value = true
  try {
    values.value = await props.save(values.value)
    $q.notify({ type: 'positive', message: t('common.saved') })
  } catch {
    $q.notify({ type: 'negative', message: t('adminSettings.errors.saveFailed') })
  } finally {
    saving.value = false
  }
}
defineExpose({ reload: refresh })
usePageRefresh(refresh, 15000, { enabled: () => Boolean(error.value) && !loading.value })
</script>
