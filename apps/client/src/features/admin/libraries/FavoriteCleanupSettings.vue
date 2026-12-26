<template>
  <section class="cleanup q-px-md q-py-sm">
    <q-separator class="q-mb-md" />
    <q-toggle
      v-model="enabled"
      left-label
      color="positive"
      class="full-width justify-between text-weight-medium"
      :label="$t('adminLibrary.cleanupTitle')"
    />
    <div class="cleanup-note text-caption">{{ $t('adminLibrary.cleanupAbout') }}</div>
    <div v-if="enabled" class="q-mt-md">
      <q-input
        filled
        type="number"
        min="1"
        max="3650"
        step="1"
        class="duration"
        :label="$t('adminLibrary.cleanupDays')"
        :model-value="policy.days"
        :rules="[validDuration]"
        @update:model-value="changeDays"
      />
      <q-checkbox
        :model-value="policy.require_release"
        :label="$t('adminLibrary.cleanupCheck')"
        @update:model-value="patch({ require_release: $event })"
      />
      <div v-if="policy.require_release" class="cleanup-note text-caption q-ml-xl">
        {{ $t('adminLibrary.cleanupCheckHint') }}
      </div>
      <q-checkbox
        class="row q-mt-sm"
        :model-value="policy.include_manual"
        :label="$t('adminLibrary.cleanupManual')"
        @update:model-value="patch({ include_manual: $event })"
      />
      <div
        v-if="!policy.require_release"
        class="row no-wrap items-start q-gutter-x-sm q-mt-sm text-warning"
        role="alert"
      >
        <q-icon name="mdi-alert-outline" size="20px" />
        <span>{{ $t('adminLibrary.cleanupWarning') }}</span>
      </div>
      <div class="cleanup-note text-caption q-mt-md">{{ $t('adminLibrary.cleanupKeep') }}</div>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const policy = defineModel({ type: Object, required: true })
const { t } = useI18n()

function patch(values) {
  policy.value = { ...policy.value, ...values }
}

const enabled = computed({
  get: () => policy.value.days !== 0,
  set: (value) => {
    // Every new opt-in starts with both safety checks in place.
    policy.value = { days: value ? 30 : 0, include_manual: false, require_release: true }
  },
})

function changeDays(value) {
  // An empty field or typed zero is invalid. Only the switch can disable cleanup.
  patch({ days: Number(value) || null })
}

function validDuration(value) {
  return (
    (Number.isInteger(Number(value)) && value >= 1 && value <= 3650) ||
    t('adminLibrary.cleanupRange')
  )
}
</script>

<style scoped>
.cleanup-note {
  max-width: 76ch;
  opacity: 0.78;
}

.duration {
  max-width: 20rem;
}
</style>
