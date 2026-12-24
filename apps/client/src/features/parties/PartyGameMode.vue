<template>
  <div class="q-mt-sm">
    <q-select
      :model-value="modelValue"
      dark
      outlined
      dense
      emit-value
      map-options
      :label="$t('party.controllerLayout')"
      :options="[
        { value: 'single', label: $t('party.onePad') },
        { value: 'multi', label: $t('party.manyPads') },
      ]"
      @update:model-value="$emit('update:modelValue', $event)"
    />
    <p class="text-caption text-grey-5 q-my-sm">
      {{ $t(modelValue === 'multi' ? 'party.multiHint' : 'party.singleHint') }}
    </p>
  </div>
</template>

<script setup>
defineProps({ modelValue: { type: String, required: true } })
defineEmits(['update:modelValue'])
</script>
