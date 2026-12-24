<template>
  <div
    v-if="editing && guide"
    class="layout-guides"
    :style="{ '--guide-x': guide.x + 'px', '--guide-y': guide.y + 'px' }"
  />
  <TouchActionEditor
    :pad-only="padOnly"
    v-if="editing && editorAction"
    :item="positions[editorAction.id]"
    :radial="editorAction.radial"
    @close="editorAction = null"
    @remove="changeAction(null)"
    @save="changeAction"
  />
  <div v-if="editing" class="layout-tools">
    <q-btn
      flat
      dense
      :icon="preview ? 'mdi-pencil' : 'mdi-eye-outline'"
      :aria-pressed="preview"
      :aria-label="$t('playPage.layoutPreview')"
      @click="togglePreview"
    />
    <span v-if="preview" class="layout-hint">{{ $t('playPage.previewHint') }}</span>
    <template v-else>
      <template v-if="actions">
        <q-btn
          flat
          dense
          icon="mdi-plus-circle-outline"
          :aria-label="$t('playPage.addAction')"
          @click="openAction(false)"
        />
        <q-btn
          flat
          dense
          icon="mdi-chart-donut"
          :aria-label="$t('playPage.addWheel')"
          @click="openAction(true)"
        />
        <q-btn
          v-if="positions[selected]?.items"
          flat
          dense
          icon="mdi-pencil"
          :aria-label="$t('playPage.editAction')"
          @click="openAction(isWheel(positions[selected]), selected)"
        />
      </template>
      <q-btn
        flat
        dense
        icon="mdi-grid"
        :aria-label="$t('playPage.layoutGrid')"
        :color="grid ? 'primary' : undefined"
        :aria-pressed="grid"
        @click="grid = !grid"
      />
      <q-btn
        flat
        dense
        icon="mdi-undo"
        :aria-label="$t('playPage.layoutUndo')"
        :disable="!canUndo"
        @click="undo"
      />
      <q-btn
        flat
        dense
        icon="mdi-restore"
        :aria-label="$t('playPage.layoutReset')"
        @click="resetLayout"
      />
      <q-btn
        flat
        dense
        icon="mdi-close"
        :aria-label="$t('playPage.cancel')"
        @click="finishLayout(false)"
      />
      <q-btn
        flat
        dense
        color="positive"
        icon="mdi-check"
        :aria-label="$t('playPage.layoutSave')"
        @click="finishLayout(true)"
      />
      <label v-if="selected" class="layout-size">
        <q-icon name="mdi-resize" size="18px" />
        <input
          v-model.number="size"
          @change="endResize"
          type="range"
          min="50"
          max="200"
          step="5"
          :aria-label="$t('playPage.touchScale')"
        />
        <output>{{ size }}%</output>
      </label>
      <span v-else class="layout-hint">{{ $t('playPage.layoutHint') }}</span>
    </template>
  </div>
</template>
<script setup>
import TouchActionEditor from './TouchActionEditor.vue'
import { generateDeviceId } from 'src/shared/session/deviceIdentity'
import { isWheel } from 'src/features/gaming/controllers/touchActions'

const props = defineProps({
  layout: { type: Object, required: true },
  actions: Boolean,
  padOnly: Boolean,
})
const editorAction = defineModel('editor')
const {
  editing,
  positions,
  selected,
  size,
  finishLayout,
  resetLayout,
  grid,
  guide,
  preview,
  togglePreview,
  canUndo,
  undo,
  action,
  endResize,
} = props.layout
function openAction(radial, id) {
  editorAction.value = { radial, id: id || 'action-' + generateDeviceId() }
}
function changeAction(value) {
  action(editorAction.value.id, value)
  editorAction.value = null
}
</script>
<style scoped lang="scss">
.layout-guides {
  position: absolute;
  inset: 0;
  pointer-events: none;
  z-index: 35;
  background:
    linear-gradient(#72e4ff, #72e4ff) var(--guide-x) 0/1px 100% no-repeat,
    linear-gradient(#72e4ff, #72e4ff) 0 var(--guide-y) / 100% 1px no-repeat;
}
.layout-tools {
  position: absolute;
  flex-wrap: wrap;
  justify-content: center;
  width: max-content;
  z-index: 40;
  top: max(18%, env(safe-area-inset-top));
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  padding: 4px;
  max-width: 98%;
  background: var(--game-panel);
  border: 1px solid #82ceff88;
  border-radius: 16px;
  color: white;
  .q-btn {
    min-width: min(11vw, 42px);
    min-height: 40px;
  }
  .layout-size,
  .layout-hint {
    width: min(210px, 85vw);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    border-left: 1px solid #ffffff38;
    padding: 4px 12px;
    font-size: 13px;
    min-height: 36px;
    text-align: center;
    input {
      flex: 1;
      min-width: 0;
      accent-color: #70dcff;
      height: 32px;
    }
    output {
      min-width: 42px;
      font-variant-numeric: tabular-nums;
    }
  }
}
</style>
