<template>
  <q-select
    v-for="field in fields"
    :key="field.key"
    :model-value="field.selected"
    :options="field.options"
    :label="field.label"
    :loading="saving"
    :disable="saving"
    :error="field.key === 'rom' && !!errorText"
    :error-message="field.key === 'rom' ? errorText : ''"
    class="game-version q-mb-md"
    dark
    outlined
    dense
    options-dense
    emit-value
    map-options
    hide-bottom-space
    @update:model-value="field.select"
  >
    <template #prepend><q-icon name="mdi-gamepad-variant-outline" size="20px" /></template>
    <template #option="{ itemProps, opt }">
      <q-item v-bind="itemProps">
        <q-item-section>
          <q-item-label>{{ opt.label }}</q-item-label>
          <q-item-label v-if="opt.name" caption class="game-version__name">{{
            opt.name
          }}</q-item-label>
        </q-item-section>
        <q-item-section v-if="field.selected === opt.value" side>
          <q-icon name="mdi-check" color="primary" />
        </q-item-section>
      </q-item>
    </template>
  </q-select>
  <q-btn
    v-if="failed"
    outline
    no-caps
    icon="mdi-refresh"
    :label="t('game.retryRoms')"
    @click="load"
  />
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getGamePlatforms, selectGameRom } from './coordinatorService'

const props = defineProps({
  gameId: { type: String, required: true },
  editions: { type: Array, default: () => [] },
  installed: Boolean,
})
const emit = defineEmits(['saving', 'edition'])
const { t } = useI18n()
const options = ref([])
const selected = ref(null)
const saving = ref(false)
const failed = ref(false)
const errorText = ref('')
let disposed = false

const fields = computed(() => {
  const available = []
  if (props.editions.length > 1) {
    available.push({
      key: 'edition',
      label: t('game.edition'),
      selected: props.gameId,
      options: props.editions.map((row) => ({
        value: row.guid,
        label: row.title,
        name: row.installed ? t('playPage.gameInstalled') : '',
      })),
      select(value) {
        if (value !== props.gameId && props.editions.some((row) => row.guid === value))
          emit('edition', value)
      },
    })
  }
  if (options.value.length > 1) {
    available.push({
      key: 'rom',
      label: t('game.romVersion'),
      options: options.value,
      selected: selected.value,
      select: save,
    })
  }
  return available
})

function label(name) {
  const tags = Array.from(name.matchAll(/\(([^)]+)\)|\[([^\]]+)\]/g), (m) => m[1] || m[2])
    .filter((tag) => tag !== '!')
    .map((tag) => {
      if (/^(Europe|USA|Japan|World|Germany)$/i.test(tag))
        return t('game.regions.' + tag.toLowerCase())
      if (/^[A-Za-z]{2}(,[A-Za-z]{2})+$/.test(tag)) return tag.replaceAll(',', ', ').toUpperCase()
      return tag
    })
  return tags.join(' · ') || name
}

async function load() {
  failed.value = false
  try {
    const platforms = await getGamePlatforms(props.gameId)
    if (disposed) return
    const entries = platforms.flatMap((p) =>
      (p.roms || []).map((r) => ({
        value: r.file_guid,
        selected: r.selected,
        name: r.name,
        label: [p.label, label(r.name)].filter(Boolean).join(' · '),
      })),
    )
    const labels = new Set()
    const ambiguous = new Set()
    for (const entry of entries) {
      if (labels.has(entry.label)) ambiguous.add(entry.label)
      labels.add(entry.label)
    }
    for (const entry of entries) if (ambiguous.has(entry.label)) entry.label = entry.name
    options.value = entries
    selected.value = entries.find((opt) => opt.selected)?.value ?? null
  } catch {
    failed.value = true
  }
}

async function save(value) {
  if (saving.value || selected.value === value || !options.value.some((o) => o.value === value))
    return
  saving.value = true
  emit('saving', true)
  errorText.value = ''
  try {
    await selectGameRom(props.gameId, value)
    selected.value = value
  } catch {
    errorText.value = t('game.romSaveError')
  } finally {
    saving.value = false
    if (!disposed) emit('saving', false)
  }
}

onMounted(() => {
  if (props.installed) void load()
})
onUnmounted(() => {
  disposed = true
  if (saving.value) emit('saving', false)
})
</script>

<style scoped>
.game-version {
  width: min(100%, 28rem);
  min-width: 0;
}
.game-version :deep(.q-field__native > span) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.game-version__name {
  overflow-wrap: anywhere;
}
</style>
