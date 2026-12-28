<template>
  <q-card class="package-dialog">
    <q-form @submit="submit">
      <q-toolbar>
        <q-toolbar-title>{{ t('installations.register') }}</q-toolbar-title>
        <q-btn flat round icon="mdi-close" :aria-label="t('common.close')" v-close-popup />
      </q-toolbar>
      <q-card-section class="q-gutter-y-md">
        <p class="text-body2">{{ t('installations.inbox') }}</p>
        <q-input
          outlined
          v-model.trim="form.directory"
          maxlength="512"
          :label="t('installations.folder')"
          placeholder="Example/1.0"
          required
        />
        <div class="row q-col-gutter-x-md q-gutter-y-md q-mt-none">
          <q-input
            class="col-12 col-sm-6"
            outlined
            v-model.trim="form.release"
            maxlength="100"
            :label="t('installations.release')"
            required
          />
          <q-input
            class="col-12 col-sm-6"
            outlined
            v-model.trim="form.edition"
            maxlength="100"
            :label="t('installations.edition')"
            required
          />
        </div>
        <q-select
          outlined
          v-model="form.source"
          emit-value
          map-options
          :options="sources"
          :label="t('installations.source')"
        />
        <q-input
          v-if="form.source !== 'local'"
          outlined
          v-model.trim="form.product"
          maxlength="128"
          :label="t('installations.product')"
          required
        />
        <div v-if="error" role="alert" class="text-warning">{{ error }}</div>
      </q-card-section>
      <q-card-actions align="right" class="q-pa-md">
        <q-btn flat no-caps :label="t('common.cancel')" v-close-popup />
        <q-btn
          type="submit"
          unelevated
          no-caps
          color="primary"
          :label="t('installations.register')"
          :loading="busy"
        />
      </q-card-actions>
    </q-form>
  </q-card>
</template>
<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { registerBuild, message } from './installationService'
import { stores } from './buildForms'
const props = defineProps({ game: { type: String, required: true } })
const emit = defineEmits(['created'])
const { t } = useI18n()
const form = ref({ directory: '', edition: 'Standard', release: '', source: 'local', product: '' })
const sources = computed(() => [
  { label: t('installations.local'), value: 'local' },
  ...Object.entries(stores).map(([value, label]) => ({ value, label })),
])
const busy = ref(false)
const error = ref('')
async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const registration = { ...form.value, game: props.game }
    if (registration.source === 'local') delete registration.product
    emit('created', await registerBuild(registration))
  } catch (err) {
    error.value = message(t, err.response?.data?.detail)
  } finally {
    busy.value = false
  }
}
</script>
<style scoped>
.package-dialog {
  width: 32rem;
  max-width: 95vw;
}
</style>
