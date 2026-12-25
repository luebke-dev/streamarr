<template>
  <section class="section-container music-mixes" :aria-label="t('audioPlayer.mix.heading')">
    <q-btn
      v-for="mix in mixes"
      :key="mix.id"
      flat
      no-caps
      align="left"
      class="music-mix"
      :style="{ '--mix-color': mix.color }"
      @click="openMusicMix(mix.id)"
    >
      <q-icon :name="mix.icon" size="22px" />
      <span>{{ t('audioPlayer.mix.' + mix.id) }}</span>
    </q-btn>
  </section>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { openMusicMix } from './musicPlayback'

const { t } = useI18n()
const mixes = [
  { id: 'daily', icon: 'mdi-weather-sunset', color: '#ffc581' },
  { id: 'on_repeat', icon: 'mdi-repeat', color: '#af9bff' },
  { id: 'rediscover', icon: 'mdi-history', color: '#81dacf' },
  { id: 'unplayed', icon: 'mdi-compass-outline', color: '#89bfff' },
]
</script>

<style scoped lang="scss">
.music-mixes {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.music-mix {
  border-radius: 12px;
  min-height: 60px;
  padding: 8px 14px;
  background: linear-gradient(110deg, color-mix(in srgb, var(--mix-color) 13%, #111), #151515);
  border: 1px solid #ffffff0f;
  text-align: left;
  .q-icon {
    color: var(--mix-color);
    margin-right: 12px;
  }
  :deep(.q-btn__content) {
    flex-wrap: nowrap;
    line-height: 1.25;
  }
}
@media (max-width: 860px) {
  .music-mixes {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .music-mix {
    min-height: 50px;
    padding: 8px;
    font-size: 13px;
    .q-icon {
      margin-right: 7px;
    }
    span {
      overflow-wrap: anywhere;
    }
  }
}
</style>
