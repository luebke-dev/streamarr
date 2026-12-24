<template>
  <div class="q-mb-sm">
    <q-select
      v-model="mode"
      dense
      outlined
      emit-value
      map-options
      :label="$t(left ? 'playPage.leftControl' : 'playPage.rightControl')"
      :options="
        modes.map((value) => ({
          value,
          label: $t(left && value === 'stick' ? 'playPage.leftStick' : 'playPage.camera_' + value),
        }))
      "
    />
    <div v-if="mode === 'floating'" class="text-caption q-mt-xs">
      {{ $t('playPage.floatingHint') }}
    </div>
    <div v-if="mode === 'swipe'" class="text-caption q-mt-xs">
      {{ $t(left ? 'playPage.movementHint' : 'playPage.cameraHint') }}
      <div>{{ $t(left ? 'playPage.movementSpeed' : 'playPage.cameraSpeed') }} · {{ speed }}×</div>
      <q-slider
        v-model="speed"
        :min="0.25"
        :max="10"
        :step="0.05"
        :aria-label="$t(left ? 'playPage.movementSpeed' : 'playPage.cameraSpeed')"
      />
      <div class="row justify-between">
        <q-btn
          v-for="preset in [1, 3, 6, 10]"
          :key="preset"
          flat
          dense
          :color="speed === preset ? 'primary' : undefined"
          :aria-pressed="speed === preset"
          :label="preset + '×'"
          @click="speed = preset"
        />
      </div>
    </div>
  </div>
</template>
<script setup>
defineProps({ left: Boolean })
const mode = defineModel({ type: String, default: 'stick' })
const speed = defineModel('speed', { type: Number, default: 1 })
const modes = ['stick', 'floating', 'swipe', 'hidden']
</script>
