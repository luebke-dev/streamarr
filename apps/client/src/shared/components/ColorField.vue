<template>
  <q-input
    outlined
    dark
    dense
    :model-value="modelValue || ''"
    :label="label"
    :hint="hint || undefined"
    :disable="disable"
    :clearable="clearable"
    @update:model-value="(v) => $emit('update:modelValue', v || null)"
  >
    <template v-slot:prepend>
      <div class="color-swatch" :style="{ backgroundColor: modelValue || 'transparent' }" />
    </template>
    <template v-slot:append>
      <q-btn round flat dense icon="mdi-palette-outline" :aria-label="label" :disable="disable">
        <q-popup-proxy cover transition-show="scale" transition-hide="scale" @before-show="onOpen">
          <q-color
            :model-value="pickerValue"
            :format-model="opaque ? 'hex' : 'hexa'"
            no-header-tabs
            class="bg-dark"
            @update:model-value="(v) => $emit('update:modelValue', v)"
          />
        </q-popup-proxy>
      </q-btn>
    </template>
  </q-input>
</template>

<script setup>
import { ref } from 'vue'
import { isOpaqueHex } from 'src/shared/utils/brandingTheme'

const props = defineProps({
  modelValue: { type: [String, null], default: null },
  label: { type: String, default: '' },
  hint: { type: String, default: '' },
  disable: { type: Boolean, default: false },
  clearable: { type: Boolean, default: false },
  opaque: { type: Boolean, default: false },
})
defineEmits(['update:modelValue'])

// Pre-fill the q-color picker with a sensible default when no value is
// set yet, so the swatch grid isn't blank on first open.
const pickerValue = ref('#ffffffff')
function onOpen() {
  pickerValue.value = props.opaque
    ? isOpaqueHex(props.modelValue)
      ? props.modelValue
      : '#ffffff'
    : props.modelValue || '#ffffffff'
}
</script>

<style scoped>
.color-swatch {
  width: 20px;
  height: 20px;
  border-radius: 3px;
  border: 1px solid rgba(255, 255, 255, 0.3);
}
</style>
