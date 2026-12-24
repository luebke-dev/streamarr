<template>
  <section
    class="phone-surface"
    data-tv-game
    :class="{
      editing: editing && !preview && !editorAction,
      'layout-grid': editing && grid && !preview,
    }"
    @pointerdown.capture="surface"
    @pointermove.capture="surface"
    @pointerup.capture="surface"
    @pointercancel.capture="surface"
    @lostpointercapture.capture="surface"
    @click.capture="intercept"
  >
    <div v-if="!editing" class="phone-header">
      <div class="row no-wrap items-center q-gutter-x-sm">
        <span class="connected-dot" aria-hidden="true" />
        <strong>{{ t('party.couch.player', { n: player }) }}</strong>
        <span v-if="connected" class="phone-brand row items-center no-wrap" role="status">
          <q-icon name="mdi-controller" size="18px" class="q-mr-xs" />
          {{ t('party.couch.padConnected') }}
        </span>
        <span v-else class="phone-brand">Streamarr</span>
      </div>
      <div class="row no-wrap items-center">
        <q-btn
          flat
          round
          dense
          icon="mdi-tune-variant"
          :aria-label="t('party.couch.phoneSettings')"
          @click="openSettings"
        />
        <q-btn
          v-if="canExpand"
          flat
          dense
          round
          icon="mdi-fullscreen"
          :aria-label="t('party.couch.phoneFullscreen')"
          @click="expand"
        />
        <q-btn
          round
          dense
          flat
          icon="mdi-link-off"
          :aria-label="t('party.couch.phoneDisconnect')"
          @click="$emit('exit')"
        />
      </div>
    </div>
    <div class="turn-phone" v-if="!editing">
      <q-icon name="mdi-phone-rotate-landscape" size="30px" />
      <span>{{ t('party.couch.rotatePhone') }}</span>
    </div>
    <TouchLayoutTools
      v-if="editing"
      :layout="layout"
      actions
      pad-only
      v-model:editor="editorAction"
    />
    <TouchGamepad
      ref="pad"
      :key="String(editing) + personal + layouts.game.value.index + preview"
      v-bind="touchGamepadOptions(controls, editing, preview)"
      :actions-blocked="settings || !!editorAction"
      :positions="padPositions"
      @input="onTouch"
    />
  </section>
  <q-dialog v-model="settings" position="right" @before-hide="profile.flush()">
    <q-card class="phone-settings" dark>
      <div class="row items-center q-mb-md">
        <strong class="col text-subtitle1 text-weight-medium">{{
          t('party.couch.phoneSettings')
        }}</strong>
        <q-btn dense round flat icon="mdi-close" :aria-label="t('auth.qrClose')" v-close-popup />
      </div>
      <TouchControlSettings
        :profile="profile"
        :game-id="gameId"
        :temporary="temporary"
        pad-only
        @edit="edit"
      />
      <p class="text-caption text-grey-4 q-mt-md">
        {{ t('party.couch.' + (temporary ? 'temporaryPad' : 'padOnly')) }}
      </p>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { computed, watch, ref, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCompanionPad } from './useCompanionPad'
import { useAuthStore } from 'src/shared/session/auth'
import {
  touchGamepadOptions,
  useGameControlProfile,
  useGameLayout,
} from 'src/features/gaming/controllers/useGameLayout'
import { isPad } from 'src/features/gaming/controllers/touchActions'
import TouchControlSettings from 'src/features/gaming/controllers/TouchControlSettings.vue'
import TouchLayoutTools from 'src/features/gaming/controllers/TouchLayoutTools.vue'
import TouchGamepad from 'src/features/gaming/controllers/TouchGamepad.vue'

const props = defineProps({
  player: { type: Number, required: true },
  gameId: String,
  temporary: Boolean,
  android: Boolean,
})
const emit = defineEmits(['input', 'exit'])
const { t } = useI18n()
const profile = useGameControlProfile(props.gameId, props.temporary ? null : useAuthStore(), {
  temporary: props.temporary,
})
const { controls, personal, layouts } = profile
const layout = useGameLayout(controls)
const { editing, grid, preview, intercept, positions } = layout
const editorAction = ref(null),
  pad = ref(null),
  settings = ref(false)
const canExpand = !!document.fullscreenEnabled
// Preserve keyboard shortcuts in the saved layout, but don't offer them on
// the gamepad-only channel. A hidden key must never be converted into a pad.
const padPositions = computed(() =>
  Object.fromEntries(
    Object.entries(positions.value).filter(
      ([, v]) => !v?.items || v.items.every((e) => isPad(e.code) && (e.mods || []).every(isPad)),
    ),
  ),
)
function surface(e) {
  if (settings.value) return
  if (!editing.value || preview.value) {
    if (pad.value?.stickGesture(e, e.target === e.currentTarget)) return
  }
  if (editing.value) intercept(e)
}
const { onTouch, connected } = useCompanionPad({
  android: props.android,
  blocked: computed(() => editing.value || settings.value),
  send: (state) => emit('input', state),
})

function openSettings() {
  settings.value = true
  pad.value?.reset()
}
function edit() {
  settings.value = false
  layout.editLayout()
}
async function expand() {
  if (document.fullscreenElement) return document.exitFullscreen().catch(() => {})
  await document.documentElement.requestFullscreen().catch(() => {})
  if (document.fullscreenElement) await screen.orientation?.lock?.('landscape').catch(() => {})
}
watch(editing, (active) => {
  if (!active) editorAction.value = null
})
onBeforeUnmount(profile.flush)
</script>
<style scoped lang="scss" src="src/css/gameEditing.scss"></style>
<style scoped>
.phone-surface {
  --game-panel: #121d2b;
  position: absolute;
  inset: 0;
  container-type: size;
  user-select: none;
  touch-action: none;
  -webkit-user-select: none;
  -webkit-touch-callout: none;
}
.phone-header {
  position: absolute;
  z-index: 5;
  top: max(env(safe-area-inset-top), 6px);
  left: max(16px, env(safe-area-inset-left));
  right: max(12px, env(safe-area-inset-right));
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 15px;
}
.phone-header .q-btn {
  width: 42px;
  height: 42px;
}
.phone-brand {
  font-size: 12px;
  color: #9cacc1;
  letter-spacing: 0.03em;
}
.connected-dot {
  height: 9px;
  width: 9px;
  display: inline-block;
  background: #52df9c;
  border-radius: 50%;
  box-shadow: 0 0 9px #52df9c55;
}
.phone-settings {
  width: min(380px, 100vw);
  padding: max(15px, env(safe-area-inset-top)) 20px max(16px, env(safe-area-inset-bottom));
  background: #10141c;
  color: white;
  max-height: 100dvh;
}
.turn-phone {
  display: none;
}
@media (orientation: portrait) {
  .turn-phone {
    position: absolute;
    inset: 30% 18% auto;
    display: grid;
    justify-items: center;
    gap: 8px;
    pointer-events: none;
    color: #a8bed2;
    text-align: center;
  }
}
</style>
