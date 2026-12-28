<template>
  <div class="q-pt-md">
    <q-item tag="label" class="q-px-none q-mb-sm" clickable>
      <q-item-section>
        <q-item-label>{{ label('enabled') }}</q-item-label>
        <q-item-label caption>{{ label(game ? 'gameHelp' : 'videoHelp') }}</q-item-label>
      </q-item-section>
      <q-item-section side>
        <q-toggle
          :model-value="row.enabled"
          :disable="busy"
          :aria-label="label('enabled')"
          @update:model-value="save({ enabled: $event })"
        />
      </q-item-section>
    </q-item>
    <div v-if="row.enabled" class="options">
      <q-select
        v-for="field in fields"
        :key="field.key"
        outlined
        dense
        emit-value
        map-options
        :disable="busy"
        :model-value="row.preview[field.key]"
        :options="field.options"
        :label="label(field.key)"
        :aria-label="label(field.key)"
        @update:model-value="change(field.key, $event)"
      />
    </div>
    <div v-if="row.enabled && showLimits" class="text-caption text-secondary-note q-mt-md">
      {{ label(game ? 'gameLimits' : 'videoLimits') }}
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { updateOverlayTemplate } from './overlayService'

const props = defineProps({ row: { type: Object, required: true }, game: Boolean })
const emit = defineEmits(['saved'])
const { t } = useI18n()
const $q = useQuasar()
const label = (key) => t('adminOverlays.previewOptions.' + key)
const busy = ref(false)
const showLimits = computed(() => {
  const { card, hero } = props.row.preview
  return card === 'live' || hero === 'live'
})

const fields = computed(() => {
  const { card, hero, link } = props.row.preview
  const modes = ['off', 'still', 'live'].map((value) => ({
    value,
    label: label(value === 'live' && !props.game ? 'scene' : value),
  }))
  const options = ['card', 'hero'].map((key) => ({ key, options: modes }))
  if (card === 'off' && hero === 'off') return options
  const choices = (key, values, unit) =>
    options.push({
      key,
      options: values.map((value) => ({ value, label: value + ' ' + unit })),
    })
  const rates = [6, 12, 15, 24, 30]
  if (props.game) {
    if (card === 'live') choices('card_fps', [1, 3, 6], 'FPS')
    if (hero === 'live') choices('hero_fps', rates, 'FPS')
    if (hero !== 'off') choices('hero_width', [1280, 1920, 2560], 'px')
    options.push({ key: 'parked', options: modes })
  } else if (showLimits.value) {
    choices('interval_seconds', [10, 20, 30, 60], 's')
  }
  options.push({ key: 'link', options: modes })
  if (props.game && link === 'live' && hero === 'live') choices('link_fps', rates, 'FPS')
  return options
})

function change(key, value) {
  if (value !== props.row.preview[key]) save({ preview: { ...props.row.preview, [key]: value } })
}

async function save(patch) {
  if (busy.value) return
  busy.value = true
  try {
    emit('saved', await updateOverlayTemplate(props.row.guid, patch))
  } catch {
    $q.notify({ type: 'negative', message: t('adminOverlays.saveFailed') })
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.options {
  display: grid;
  gap: 1rem;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
}
.options > * {
  min-width: 0;
}
.text-secondary-note {
  opacity: 0.75;
}
</style>
