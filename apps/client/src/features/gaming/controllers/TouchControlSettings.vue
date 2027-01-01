<template>
  <div v-if="gameId || temporary" class="profile-picker">
    <template v-if="!temporary">
      <div class="row no-wrap items-center q-mb-xs">
        <strong>{{ $t('playPage.layoutProfile') }}</strong>
        <span class="ellipsis q-ml-sm">{{ gameTitle }}</span>
      </div>
      <div class="profile-switch" role="group" :aria-label="$t('playPage.layoutProfile')">
        <q-btn
          v-for="own in [false, true]"
          :key="String(own)"
          flat
          no-caps
          :aria-pressed="personal === own"
          :icon="own ? 'mdi-gamepad-variant' : 'mdi-earth'"
          :label="$t(own ? 'playPage.layoutGame' : 'playPage.layoutDefault')"
          @click="selectProfile(own)"
        />
      </div>
      <GameProfilePicker v-if="personal" :layouts="layouts" />
    </template>
    <label class="row items-center justify-between q-mt-sm">
      {{ $t('playPage.sharedGcd') }}
      <select class="gcd-select" v-model="controls.gcdSeconds">
        <option :value="0">{{ $t('playPage.gcdOff') }}</option>
        <option v-for="n in 40" :key="n" :value="n / 10">{{ (n / 10).toLocaleString() }} s</option>
      </select>
    </label>
  </div>
  <details v-if="desktopInput">
    <summary>{{ $t('playPage.gameInputProfile') }}</summary>
    <div class="column">
      <q-toggle
        v-for="name in ['relative', 'swapMouse', 'reverseScroll', 'swapFace']"
        :key="name"
        v-model="controls[name]"
        dense
        :label="$t('playPage.input' + name)"
      />
      <label
        >{{ $t('playPage.inputDeadzone') }} · {{ Math.round(controls.deadzone * 100) }}%
        <input type="range" min="0" max="0.45" step="0.01" v-model.number="controls.deadzone" />
      </label>
    </div>
  </details>

  <q-btn
    outline
    no-caps
    icon="mdi-cursor-move"
    class="full-width q-mb-sm"
    :label="$t('playPage.layoutEdit')"
    :disable="toolbarLocked"
    @click="$emit('edit')"
  />
  <div v-if="touchMode === 'pad'" class="column q-gutter-y-sm q-mb-sm">
    <q-toggle dense v-model="controls.touchFade" :label="$t('playPage.touchFade')" />
    <q-toggle
      v-if="showLens"
      dense
      v-model="controls.touchLens"
      :label="$t('playPage.touchLens')"
    />
    <small v-if="showLens && controls.touchLens">{{ $t('playPage.touchLensHint') }}</small>
  </div>
  <TouchCameraSettings
    v-if="touchMode === 'pad'"
    left
    v-model="controls.leftControl"
    v-model:speed="controls.movementSpeed"
  />
  <TouchCameraSettings
    v-if="touchMode === 'pad'"
    v-model="controls.rightControl"
    v-model:speed="controls.cameraSpeed"
  />
  <div class="row items-center justify-between q-mb-xs">
    <strong>{{ $t('playPage.lockSticks') }}</strong>
    <q-toggle
      v-if="['stick', 'floating'].includes(controls.leftControl)"
      v-model="controls.lockLeft"
      dense
      :label="$t('playPage.lockLeft')"
    />
    <q-toggle
      v-if="['stick', 'floating'].includes(controls.rightControl)"
      v-model="controls.lockRight"
      dense
      :label="$t('playPage.lockRight')"
    />
  </div>
  <label
    v-for="field in fields"
    v-show="
      field.key !== 'lockRadius' ||
      (['stick', 'floating'].includes(controls.leftControl) && controls.lockLeft) ||
      (['stick', 'floating'].includes(controls.rightControl) && controls.lockRight)
    "
    :key="field.key"
    >{{ $t('playPage.' + field.key) }} · {{ controls[field.key] }}
    <input
      type="range"
      :min="field.min"
      :max="field.max"
      :step="field.step || 1"
      v-model.number="controls[field.key]"
    />
  </label>
</template>
<script setup>
import TouchCameraSettings from './TouchCameraSettings.vue'
import GameProfilePicker from 'src/features/gaming/overlays/GameProfilePicker.vue'
import { touchFields } from 'src/features/gaming/sessions/gamePreferences'
const props = defineProps({
  profile: { type: Object, required: true },
  gameId: String,
  gameTitle: String,
  touchMode: { type: String, default: 'pad' },
  toolbarLocked: Boolean,
  showLens: Boolean,
  temporary: Boolean,
  padOnly: Boolean,
  desktopInput: Boolean,
})
defineEmits(['edit'])
const { controls, personal, layouts, selectProfile } = props.profile
const fields = props.padOnly
  ? touchFields
  : [...touchFields, { key: 'mouseSpeed', min: 0.1, max: 3, step: 0.1 }]
</script>
<style scoped lang="scss">
label > input[type='range'] {
  display: block;
  width: 100%;
  margin: 8px 0;
}
.profile-picker {
  margin-bottom: 12px;
  span {
    color: #b6c7d9;
  }
}
.gcd-select {
  background: #172539;
  color: white;
  padding: 8px;
  border: 0;
  border-radius: 10px;
}
.profile-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  background: #ffffff12;
  padding: 3px;
  border-radius: 20px;
  .q-btn {
    border-radius: 18px;
    padding: 4px;
  }
  [aria-pressed='true'] {
    background: #1468bf;
  }
}
</style>
