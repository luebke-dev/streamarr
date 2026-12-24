<template>
  <q-dialog :model-value="modelValue" @update:model-value="$emit('update:modelValue', $event)">
    <q-card dark style="width: 440px; max-width: 96vw">
      <q-card-section>
        <div class="text-h6">{{ $t('player.reportProblem') }}</div>
      </q-card-section>
      <q-card-section>
        <q-option-group v-model="reason" :options="reasonOptions" color="primary" />
        <q-input
          maxlength="1500"
          autogrow
          v-model="details"
          :label="$t('player.reportDetails')"
          outlined
          dense
          dark
          class="q-mt-md"
        />
      </q-card-section>
      <q-card-actions align="right">
        <q-btn flat :label="$t('common.cancel')" @click="close" />
        <q-btn
          color="negative"
          :label="$t('player.reportSubmit')"
          :loading="submitting"
          @click="submit"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useQuasar } from 'quasar'
import { issueReasons } from 'src/features/acquisition/useAcquisition'
import { useI18n } from 'vue-i18n'
import { reportPlaybackProblem } from 'src/features/acquisition/problemApi'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  mediaUuid: { type: String, required: true },
})

const emit = defineEmits(['update:modelValue', 'submitted'])

const { t } = useI18n()

const reason = ref('wrong_content')
const details = ref('')
const submitting = ref(false)

const $q = useQuasar()
const reasonOptions = computed(() =>
  Object.entries(issueReasons).map(([value, label]) => ({ label: t(label), value })),
)

const close = () => emit('update:modelValue', false)

const submit = async () => {
  submitting.value = true
  try {
    await reportPlaybackProblem(props.mediaUuid, {
      reason: reason.value,
      details: details.value || null,
    })
    details.value = ''
    emit('update:modelValue', false)
    emit('submitted')
  } catch (error) {
    logger.error('Failed to report problem:', error)
    $q.notify({ type: 'negative', message: t('acquisition.checkPermissions') })
  } finally {
    submitting.value = false
  }
}
</script>
