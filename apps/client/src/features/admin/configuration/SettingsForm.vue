<template>
  <q-linear-progress v-if="loading" indeterminate :aria-label="label" />
  <q-banner v-else-if="error" rounded class="bg-grey-10 text-warning" role="alert">
    {{ t('adminSettings.errors.loadFailed') }}
    <template #action>
      <q-btn flat no-caps :label="t('common.retry')" @click="refresh" />
    </template>
  </q-banner>
  <q-form
    v-else-if="values"
    ref="form"
    class="settings-form"
    :novalidate="trackChanges"
    @submit.prevent="submit"
  >
    <slot :values="values" :saving="saving" />
    <div class="form-actions" :class="{ 'has-changes': dirty }">
      <slot v-if="!dirty" name="actions" :saving="saving" :apply="apply" />
      <q-btn
        v-if="dirty"
        flat
        no-caps
        :label="t('common.discard')"
        :disable="saving"
        @click="discard"
      />
      <q-btn
        type="submit"
        unelevated
        no-caps
        color="primary"
        icon="mdi-check"
        :label="label"
        :disable="trackChanges && !dirty"
        :loading="saving"
      />
    </div>
  </q-form>
</template>

<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { computed, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'

const props = defineProps({
  load: { type: Function, required: true },
  save: { type: Function, required: true },
  label: { type: String, required: true },
  trackChanges: Boolean,
})
const emit = defineEmits(['dirty', 'saving'])
const { t } = useI18n()
const $q = useQuasar()
const { data: values, error, loading, refresh } = useAsyncResource(props.load, { immediate: true })
const form = ref(null)
const saving = ref(false)
const saved = ref(null)
// Only tracked forms hold a baseline. Edits to nested arrays must not mutate it.
watch(
  values,
  (value) => {
    if (props.trackChanges) saved.value = JSON.stringify(value)
  },
  { flush: 'sync' },
)
const dirty = computed(
  () => props.trackChanges && saved.value !== null && JSON.stringify(values.value) !== saved.value,
)
watch(dirty, (value) => emit('dirty', value))
watch(saving, (value) => emit('saving', value), { flush: 'sync' })

function discard() {
  if (!dirty.value || saving.value) return
  values.value = JSON.parse(saved.value)
  form.value.resetValidation()
}

function submit() {
  if (props.trackChanges && !dirty.value) return
  return apply(() =>
    props.trackChanges
      ? props.save(values.value, JSON.parse(saved.value))
      : props.save(values.value),
  )
}

async function apply(action) {
  if (saving.value || !values.value || loading.value || error.value) return
  saving.value = true
  try {
    values.value = await action()
    form.value?.resetValidation()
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
