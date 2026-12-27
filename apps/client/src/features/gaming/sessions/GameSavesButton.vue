<template>
  <q-btn
    :flat="compact"
    :round="compact"
    :dense="compact"
    :outline="!compact"
    :color="compact ? undefined : 'grey-7'"
    icon="mdi-content-save-cog-outline"
    :disable="disabled"
    :aria-label="t('gameSaves.title')"
    @click.stop="open = true"
  >
    <q-tooltip>{{ t('gameSaves.title') }}</q-tooltip>
  </q-btn>
  <GameSavesDialog v-if="open" :key="guid" :guid="guid" :title="title" @close="open = false" />
</template>

<script setup>
import { defineAsyncComponent, ref } from 'vue'
import { useI18n } from 'vue-i18n'

defineProps({
  guid: { type: String, required: true },
  title: { type: String, required: true },
  compact: Boolean,
  disabled: Boolean,
})
const GameSavesDialog = defineAsyncComponent(() => import('./GameSavesDialog.vue'))
const { t } = useI18n()
const open = ref(false)
</script>
