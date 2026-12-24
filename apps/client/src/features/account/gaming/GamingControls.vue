<template>
  <GameSettingsGroup :title="t('settings.gameControls')">
    <q-banner v-if="failed" role="alert" class="bg-transparent text-red-3">
      {{ t(loaded ? 'settings.gameSaveError' : 'settings.loadUserInfoError') }}
      <template v-if="!loaded" #action>
        <q-btn flat no-caps icon="mdi-refresh" :label="t('common.refresh')" @click="load" />
      </template>
    </q-banner>
    <q-linear-progress v-else-if="!loaded" indeterminate :aria-label="t('common.loading')" />
    <q-expansion-item
      v-if="touch"
      icon="mdi-gesture-tap"
      :label="t('playPage.gameTouch')"
      :caption="touchModes.find((m) => m.value === controls.touchMode)?.label"
    >
      <div class="q-pa-md q-gutter-y-md">
        <div class="text-caption text-grey-5">{{ t('settings.gameLayoutHint') }}</div>
        <q-select
          v-model="controls.touchMode"
          outlined
          dense
          emit-value
          map-options
          :label="t('playPage.gameTouch')"
          :options="touchModes"
        />
        <template v-if="controls.touchMode === 'pad'">
          <div class="column q-gutter-y-sm q-mb-sm">
            <q-toggle dense v-model="controls.touchFade" :label="t('playPage.touchFade')" />
            <q-toggle dense v-model="controls.touchLens" :label="t('playPage.touchLens')" />
            <small v-if="controls.touchLens">{{ t('playPage.touchLensHint') }}</small>
          </div>
          <TouchCameraSettings
            left
            v-model="controls.leftControl"
            v-model:speed="controls.movementSpeed"
          />
          <TouchCameraSettings
            v-model="controls.rightControl"
            v-model:speed="controls.cameraSpeed"
          />
          <div v-if="canLockLeft || canLockRight" class="row items-center">
            <span class="q-mr-sm">{{ t('playPage.lockSticks') }}</span>
            <q-toggle
              v-if="canLockLeft"
              v-model="controls.lockLeft"
              :label="t('playPage.lockLeft')"
            />
            <q-toggle
              v-if="canLockRight"
              v-model="controls.lockRight"
              :label="t('playPage.lockRight')"
            />
          </div>
          <div
            v-for="field in touchFields"
            v-show="
              field.key !== 'lockRadius' ||
              (canLockLeft && controls.lockLeft) ||
              (canLockRight && controls.lockRight)
            "
            :key="field.key"
          >
            {{ t('playPage.' + field.key) }} · {{ controls[field.key] }}
            <q-slider
              v-model="controls[field.key]"
              :min="field.min"
              :max="field.max"
              :step="field.step || 1"
              label
              :aria-label="t('playPage.' + field.key)"
            />
          </div>
        </template>
      </div>
    </q-expansion-item>

    <q-expansion-item
      icon="mdi-keyboard-outline"
      :label="t('settings.keyboardAndMouse')"
      :caption="loaded ? keyboard + ' · ' + speed : undefined"
    >
      <div class="q-pa-md">
        <q-select
          v-model="prefs.keyboard_layout"
          :options="keyboardLayoutOptions"
          :label="t('settings.keyboardLayout')"
          outlined
          dense
          emit-value
          map-options
          :disable="updating || !loaded"
          @update:model-value="save"
        />
        <div class="row justify-between q-mt-md">
          <span>{{ t('settings.mouseSpeed') }}</span
          ><strong>{{ speed }}</strong>
        </div>
        <q-slider
          v-model="prefs.mouse_speed"
          :min="0.1"
          :max="3"
          :step="0.1"
          label
          :aria-label="t('settings.mouseSpeed')"
          :label-value="speed"
          :disable="updating || !loaded"
          @change="save('mouse')"
        />
        <slot name="keyboard" />
      </div>
    </q-expansion-item>
    <q-expansion-item
      icon="mdi-controller-classic-outline"
      :label="t('settings.controller')"
      :caption="loaded ? t('settings.analogDeadzone') + ' ' + deadzone + ' · ' + dpad : undefined"
    >
      <div class="q-pa-md">
        <p class="text-caption text-grey-5">{{ t('settings.controllerDescription') }}</p>
        <div class="row justify-between">
          <span>{{ t('settings.analogDeadzone') }}</span
          ><strong>{{ deadzone }}</strong>
        </div>
        <q-slider
          v-model="prefs.analog_deadzone"
          :min="0"
          :max="0.5"
          :step="0.05"
          label
          :aria-label="t('settings.analogDeadzone')"
          :label-value="deadzone"
          :disable="updating || !loaded"
          @change="save"
        />
        <q-select
          v-model="prefs.dpad_mode"
          :label="t('settings.dpadMode')"
          :options="dpadModeOptions"
          outlined
          dense
          emit-value
          map-options
          class="q-mt-sm"
          :disable="updating || !loaded"
          @update:model-value="save"
        />
        <slot name="controller" />
      </div>
    </q-expansion-item>
    <slot />
  </GameSettingsGroup>
</template>

<script setup>
import GameSettingsGroup from './GameSettingsGroup.vue'
import TouchCameraSettings from 'src/features/gaming/controllers/TouchCameraSettings.vue'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import { useGameControlProfile } from 'src/features/gaming/controllers/useGameLayout'
import {
  readPreferences,
  writePreferences,
  hasTouchGameControls,
  touchFields,
} from 'src/features/gaming/sessions/gamePreferences'
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { logger } from 'src/shared/utils/logger'

const { t, locale } = useI18n()
const authStore = useAuthStore()

const touch = !isDesktopApp() && (isAndroidApp() || hasTouchGameControls())
const { controls, applyProfiles, flush } = useGameControlProfile(null, authStore)
onBeforeUnmount(flush)
const updating = ref(false)
const failed = ref(false)
const loaded = ref(false)
const prefs = ref(normalize({}))
let persisted

function normalize(values) {
  return {
    keyboard_layout: values.keyboard_layout || 'us',
    mouse_speed: typeof values.mouse_speed === 'number' ? values.mouse_speed : 1,
    analog_deadzone: typeof values.analog_deadzone === 'number' ? values.analog_deadzone : 0.15,
    dpad_mode: values.dpad_mode || 'dpad',
  }
}

const touchModes = computed(() => [
  { value: 'pad', label: t('playPage.gameController') },
  { value: 'mouse', label: t('playPage.gameTrackpad') },
  { value: 'off', label: t('settings.gameTouchOff') },
])
const canLockLeft = computed(() => ['stick', 'floating'].includes(controls.value.leftControl))
const canLockRight = computed(() => ['stick', 'floating'].includes(controls.value.rightControl))
const keyboard = computed(
  () =>
    keyboardLayoutOptions.find((opt) => opt.value === prefs.value.keyboard_layout)?.label ||
    prefs.value.keyboard_layout,
)
const speed = computed(
  () =>
    prefs.value.mouse_speed.toLocaleString(locale.value, {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    }) + '×',
)
const deadzone = computed(() => Math.round(prefs.value.analog_deadzone * 100) + ' %')
const dpad = computed(
  () => dpadModeOptions.value.find((opt) => opt.value === prefs.value.dpad_mode)?.label,
)

// How the D-pad behaves in retro/libretro sessions (RetroArch analog_dpad_mode).
const dpadModeOptions = computed(() => [
  { value: 'dpad', label: t('settings.dpadModeDpad') },
  { value: 'left_analog', label: t('settings.dpadModeLeftAnalog') },
  { value: 'right_analog', label: t('settings.dpadModeRightAnalog') },
])

const keyboardLayoutOptions = [
  { value: 'us', label: 'English (US)' },
  { value: 'gb', label: 'English (UK)' },
  { value: 'de', label: 'Deutsch' },
  { value: 'fr', label: 'Français' },
  { value: 'es', label: 'Español' },
  { value: 'it', label: 'Italiano' },
  { value: 'pt', label: 'Português' },
  { value: 'ru', label: 'Русский' },
  { value: 'jp', label: '日本語' },
]

async function load() {
  failed.value = false
  try {
    const response = await authStore.fetchGamingPreferences()
    if (touch) applyProfiles(response)
    persisted = normalize(response)
    prefs.value = { ...persisted }
    loaded.value = true
  } catch (error) {
    failed.value = true
    logger.warn('Failed to load gaming settings', error)
  }
}

async function save(field) {
  if (!loaded.value || updating.value) return
  updating.value = true
  failed.value = false
  try {
    const saved = await authStore.updateGamingPreferences({ ...prefs.value })
    persisted = normalize(saved)
    writePreferences({
      ...readPreferences(),
      mouseSpeed: persisted.mouse_speed,
      deadzone: persisted.analog_deadzone,
    })
    if (touch && field === 'mouse') controls.value.mouseSpeed = persisted.mouse_speed
  } catch (error) {
    failed.value = true
    logger.error('Failed to update gaming preferences:', error)
  } finally {
    prefs.value = { ...persisted }
    updating.value = false
  }
}

onMounted(load)
</script>
