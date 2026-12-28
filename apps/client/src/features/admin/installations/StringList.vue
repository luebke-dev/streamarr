<template>
  <div>
    <div class="row items-center q-col-gutter-xs">
      <div class="text-body2 col">{{ label }}</div>
      <div>
        <q-btn
          no-caps
          dense
          flat
          color="primary"
          icon="mdi-plus"
          :disable="items.length >= limit"
          :label="t('common.add')"
          @click="items = [...items, '']"
        />
      </div>
    </div>
    <div
      class="row no-wrap items-center q-gutter-x-xs q-mt-xs"
      v-for="(value, i) in items"
      :key="i"
    >
      <q-input
        dense
        outlined
        class="col"
        :model-value="value"
        :aria-label="label + ' ' + (i + 1)"
        :maxlength="maxlength"
        required
        @update:model-value="items = items.map((old, j) => (j === i ? $event : old))"
      />
      <q-btn
        dense
        round
        flat
        icon="mdi-close"
        :aria-label="t('common.remove')"
        @click="items = items.filter((_, j) => i !== j)"
      />
    </div>
  </div>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
const items = defineModel({ type: Array, required: true })
defineProps({
  label: { type: String, required: true },
  limit: { type: Number, default: 8 },
  maxlength: { type: Number, default: 512 },
})
</script>
