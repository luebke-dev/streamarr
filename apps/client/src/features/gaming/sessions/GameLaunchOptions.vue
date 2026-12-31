<template>
  <div class="game-launch-options">
    <q-select
      v-if="options.some((p) => p.can_launch)"
      v-model="resolution"
      outlined
      dark
      emit-value
      map-options
      color="white"
      :label="t('playPage.gameResolution')"
      :options="resolutions"
    />
    <div v-if="platforms.length > 1" class="text-subtitle2">
      {{ t('playPage.choosePlatform') }}
    </div>
    <div class="platform-actions">
      <q-btn
        v-for="p in options"
        :key="p.platform || 'default'"
        color="primary"
        rounded
        unelevated
        no-caps
        :icon="p.downloaded ? 'mdi-play' : 'mdi-download'"
        :disable="p.downloaded ? !p.can_launch : !p.release_available"
        :label="platformLabel(p)"
        @click="emit('select', p)"
      />
    </div>
    <p v-if="options.some((p) => !p.can_launch)" class="text-body2 text-grey-4 q-ma-none">
      {{ t('playPage.gameDownloadOnly') }}
    </p>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { gameResolutionOptions } from './gamePreferences'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'

const props = defineProps({ platforms: { type: Array, required: true } })
const emit = defineEmits(['select'])
const resolution = defineModel({ type: String })
const { t } = useI18n()
const options = computed(() =>
  props.platforms.length
    ? props.platforms
    : [{ platform: null, downloaded: true, can_launch: true }],
)
const resolutions = computed(() =>
  gameResolutionOptions(t, { desktop: isDesktopApp(), android: isAndroidApp() }),
)

function platformLabel(option) {
  const action = option.downloaded
    ? option.can_launch
      ? 'playPage.play'
      : 'playPage.gameInstalled'
    : option.can_launch
      ? 'playPage.downloadAndPlay'
      : 'common.download'
  return [option.label, option.experimental && t('adminRuntimes.experimental'), t(action)]
    .filter(Boolean)
    .join(' · ')
}
</script>

<style scoped>
.game-launch-options {
  display: grid;
  gap: 1rem;
  margin-top: clamp(1.35rem, 4vh, 2.5rem);
  max-width: 32rem;
  text-align: start;
}
.game-launch-options :deep(.q-field__control) {
  background: #080b1266;
  border-radius: 0.8rem;
}
.platform-actions {
  display: grid;
  gap: 0.75rem;
}
.platform-actions .q-btn {
  min-height: 46px;
  font-weight: 550;
}
@media (max-height: 560px) and (orientation: landscape) {
  .game-launch-options,
  .platform-actions {
    gap: 0.5rem;
  }
  .game-launch-options {
    margin-top: 1rem;
  }
}
</style>
