<template>
  <q-btn
    v-if="hidden !== null"
    :round="!withLabel"
    no-caps
    flat
    :icon="hidden ? 'mdi-thumb-down' : 'mdi-thumb-down-outline'"
    :aria-label="label"
    :aria-pressed="hidden"
    :loading="saving"
    @click="toggle"
  >
    <span v-if="withLabel" class="q-ml-sm">{{ label }}</span>
    <q-tooltip v-else>{{ label }}</q-tooltip>
  </q-btn>
</template>
<script setup>
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import {
  getRecommendationPreference,
  setRecommendationPreference,
} from 'src/services/mediaComponentsService'
import { invalidateMediaCache } from 'src/composables/useUnifiedMedia'
import { invalidateApiCache } from 'src/composables/useApiResponseCache'

const emit = defineEmits(['changed'])
const props = defineProps({ withLabel: Boolean, guid: { type: String, required: true } })
const { t } = useI18n()
const q = useQuasar()
const hidden = ref(null)
const saving = ref(false)
const label = computed(() =>
  t(hidden.value ? 'mediaDetail.undoRecommendation' : 'mediaDetail.hideRecommendation'),
)
onMounted(async () => {
  try {
    const data = await getRecommendationPreference(props.guid)
    if (typeof data.hidden === 'boolean') hidden.value = data.hidden
  } catch {
    /* Older servers do not support feedback. */
  }
})
async function toggle() {
  if (saving.value) return
  saving.value = true
  try {
    const data = await setRecommendationPreference(props.guid, !hidden.value)
    hidden.value = data.hidden
    invalidateMediaCache(props.guid)
    invalidateApiCache(['/api/lists', '/api/page-layouts/'])
    emit('changed', data.hidden)
  } catch {
    q.notify({ type: 'negative', message: t('common.error') })
  } finally {
    saving.value = false
  }
}
</script>
