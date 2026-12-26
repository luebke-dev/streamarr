<template>
  <q-btn
    class="recommendation-opt-out"
    no-caps
    :flat="withLabel"
    :outline="!withLabel && !hidden"
    :color="hidden ? 'negative' : withLabel ? undefined : 'grey-7'"
    :icon="hidden ? 'mdi-thumb-down' : 'mdi-thumb-down-outline'"
    :label="withLabel ? label : undefined"
    :aria-label="label"
    :aria-pressed="hidden"
    :disable="saving || !ready"
    :loading="saving"
    @click="toggle"
  >
    <q-tooltip v-if="!withLabel">{{ label }}</q-tooltip>
  </q-btn>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { setRecommendationPreference } from 'src/features/library/recommendations'
import { invalidateMediaCache } from 'src/features/library/mediaApi'
import { invalidateApiCache } from 'src/shared/api/responseCache'

const props = defineProps({
  guid: { type: String, required: true },
  userData: { type: Object, required: true },
  withLabel: Boolean,
})
const emit = defineEmits(['changed'])
const { t } = useI18n()
const q = useQuasar()
const saving = ref(false)
const ready = computed(() => typeof props.userData.is_recommendation_hidden === 'boolean')
const hidden = computed(() => props.userData.is_recommendation_hidden === true)
const label = computed(() =>
  t(hidden.value ? 'mediaDetail.undoRecommendation' : 'mediaDetail.hideRecommendation'),
)

async function toggle() {
  if (saving.value || !ready.value) return
  const guid = props.guid
  saving.value = true
  try {
    const result = await setRecommendationPreference(guid, !hidden.value)
    invalidateMediaCache(guid)
    invalidateApiCache(['/api/lists', '/api/playlists'])
    if (guid === props.guid) emit('changed', { is_recommendation_hidden: result.hidden })
  } catch {
    q.notify({ type: 'negative', message: t('common.actionFailed') })
  } finally {
    saving.value = false
  }
}
</script>
