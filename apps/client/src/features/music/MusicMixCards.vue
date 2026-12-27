<template>
  <section
    v-if="!radarOnly || radar"
    class="section-container music-mixes"
    :aria-label="t('audioPlayer.mix.heading')"
  >
    <q-btn
      v-for="mix in radarOnly ? [] : mixes"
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
    <q-btn
      v-if="radar"
      flat
      no-caps
      align="left"
      class="music-mix release-radar"
      @click="router.push('/playlists/' + radar.guid)"
    >
      <q-icon name="mdi-radar" size="24px" />
      <span class="col">
        {{ radar.name }}
        <small>{{ t('audioPlayer.mix.radarHint') }}</small>
      </span>
      <span v-if="radar.item_count" class="radar-count">{{ radar.item_count }}</span>
      <q-icon name="mdi-chevron-right" size="20px" />
    </q-btn>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { RELEASE_RADAR } from 'src/features/library/lists/listApi'
import { sectionListBySource } from 'src/features/library/lists/sectionLists'
import { logger } from 'src/shared/utils/logger'
import { openMusicMix } from './musicPlayback'

defineProps({ radarOnly: Boolean })
const { t } = useI18n()
const router = useRouter()
const radar = ref(null)
onMounted(async () => {
  try {
    radar.value = await sectionListBySource(RELEASE_RADAR)
  } catch (error) {
    // The local mixes remain useful when the server is offline.
    logger.debug('Release Radar unavailable', error)
  }
})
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
.release-radar {
  --mix-color: #83e3c2;
  grid-column: 1 / -1;
  small {
    display: block;
    margin-top: 3px;
    color: #bfbfbf;
    font-weight: normal;
    font-size: 0.8rem;
  }
  .radar-count {
    margin: 0 8px;
    color: var(--mix-color);
  }
  .q-icon:last-child {
    margin-right: 0;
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
