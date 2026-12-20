<template>
  <div class="media-feedback" :class="withLabel ? 'column items-start' : 'row no-wrap'">
    <q-btn
      v-for="choice in choices"
      :key="choice.name"
      no-caps
      :flat="withLabel"
      :outline="!withLabel && !choice.active"
      :color="choice.active ? choice.color : withLabel ? undefined : 'grey-7'"
      :icon="'mdi-thumb-' + choice.name + (choice.active ? '' : '-outline')"
      :aria-label="choice.label"
      :aria-pressed="choice.active"
      :disable="Boolean(saving) || !choice.ready"
      :loading="saving === choice.name"
      @click="toggle(choice)"
    >
      <span v-if="withLabel" class="q-ml-sm">{{ choice.label }}</span>
      <q-tooltip v-else>{{ choice.label }}</q-tooltip>
    </q-btn>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { setMediaLike } from 'src/services/mediaService'
import { setRecommendationPreference } from 'src/services/mediaComponentsService'
import { invalidateMediaCache } from 'src/composables/useUnifiedMedia'
import { invalidateApiCache } from 'src/composables/useApiResponseCache'

const props = defineProps({
  guid: { type: String, required: true },
  userData: { type: Object, required: true },
  withLabel: Boolean,
})
const emit = defineEmits(['changed'])
const { t } = useI18n()
const q = useQuasar()
const saving = ref(null)
const choices = computed(() => {
  const { is_liked: liked, is_recommendation_hidden: hidden } = props.userData
  return [
    {
      name: 'up',
      color: 'primary',
      active: Boolean(liked),
      ready: typeof liked === 'boolean',
      label: t(liked ? 'common.unlike' : 'common.like'),
    },
    {
      name: 'down',
      color: 'negative',
      active: Boolean(hidden),
      ready: typeof hidden === 'boolean',
      label: t(hidden ? 'mediaDetail.undoRecommendation' : 'mediaDetail.hideRecommendation'),
    },
  ]
})

async function toggle({ name, active, ready }) {
  if (saving.value || !ready) return
  const guid = props.guid
  saving.value = name
  try {
    let feedback
    if (name === 'up') {
      const updated = await setMediaLike(guid, !active)
      feedback = {
        is_liked: updated.is_liked,
        is_recommendation_hidden: updated.is_recommendation_hidden,
      }
    } else {
      const { hidden, is_liked } = await setRecommendationPreference(guid, !active)
      feedback = { is_liked: Boolean(is_liked), is_recommendation_hidden: hidden }
    }
    invalidateMediaCache(guid)
    invalidateApiCache('/api/lists')
    if (guid === props.guid) emit('changed', feedback)
  } catch {
    q.notify({ type: 'negative', message: t('common.actionFailed') })
  } finally {
    saving.value = null
  }
}
</script>

<style scoped>
.media-feedback.row {
  gap: inherit;
}
</style>
