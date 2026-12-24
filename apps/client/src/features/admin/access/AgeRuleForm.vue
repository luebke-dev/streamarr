<template>
  <q-form class="row q-col-gutter-md items-center" @submit="submit">
    <div class="col-12 col-sm">
      <q-select
        v-model="draft"
        :options="options"
        :option-label="label"
        :display-value="label(draft)"
        :label="t(media ? 'settings.minimumAge' : 'settings.maximumAge')"
        :disable="saving || disabled"
        outlined
        dense
      />
    </div>
    <div class="col-12 col-sm-auto">
      <q-btn
        type="submit"
        color="primary"
        :label="t('common.save')"
        :loading="saving"
        :disable="disabled || draft === value"
      />
    </div>
  </q-form>
  <p v-if="media" class="text-caption text-grey-5 q-mt-sm">{{ t('settings.mediaAgeHint') }}</p>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { ageLimitLabel } from 'src/shared/utils/userDisplay'

const props = defineProps({
  value: { type: Number, default: null },
  media: Boolean,
  disabled: Boolean,
  save: { type: Function, required: true },
})
const { t } = useI18n()
const $q = useQuasar()
const draft = ref(props.value)
const saving = ref(false)
const options = [null, ...Array.from({ length: 22 }, (_, age) => age)]
watch(
  () => props.value,
  (age) => {
    draft.value = age
  },
)

function label(age) {
  if (!props.media) return ageLimitLabel(age, t)
  return age == null ? t('settings.noAgeRating') : t('settings.fromAge', { age })
}

async function submit() {
  if (saving.value || props.disabled || draft.value === props.value) return
  saving.value = true
  try {
    await props.save(draft.value)
    $q.notify({ type: 'positive', message: t('settings.ageRuleSaved') })
  } catch {
    $q.notify({ type: 'negative', message: t('settings.ageRuleFailed') })
  } finally {
    saving.value = false
  }
}
</script>
