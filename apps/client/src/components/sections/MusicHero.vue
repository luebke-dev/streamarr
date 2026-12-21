<template>
  <section class="music-home" :aria-label="t('audioPlayer.browse')">
    <nav class="kinds" :aria-label="t('music')">
      <q-btn
        round
        flat
        icon="mdi-magnify"
        :aria-label="t('audioPlayer.openSearch')"
        to="/search?media_type=MUSIC"
      />
      <q-btn
        v-for="group in groups"
        :key="group.label"
        no-caps
        rounded
        unelevated
        :aria-label="t('audioPlayer.' + group.label)"
        :class="{ 'has-icon': group.icon }"
        :to="{ path: '/search', query: group.params }"
      >
        <q-icon v-if="group.icon" :name="group.icon" />
        <span>{{ t('audioPlayer.' + group.label) }}</span>
      </q-btn>
    </nav>

    <div v-if="loading && !items.length" aria-busy="true" class="quick-picks">
      <q-skeleton v-for="n in 8" :key="n" type="rect" class="rounded-borders" height="62px" />
    </div>
    <div v-else-if="featured" class="music-highlights" :class="{ split: picks.length >= 5 }">
      <section v-if="picks.length">
        <h2 class="spot-heading quick-title">{{ t('audioPlayer.yourCollection') }}</h2>
        <div class="quick-picks">
          <button
            v-for="item in picks"
            :key="item.guid"
            type="button"
            class="quick-pick"
            :data-couch-id="item.guid"
            @click="emit('navigate-to-item', item)"
          >
            <ArtworkImage v-if="cover(item)" :src="cover(item)" :ratio="1" alt="" no-spinner>
              <template #error><q-icon name="mdi-album" /></template>
            </ArtworkImage>
            <q-icon v-else name="mdi-album" size="24px" />
            <span class="ellipsis-2-lines">{{ item.title }}</span>
          </button>
        </div>
      </section>
      <section class="featured">
        <h2 class="spot-heading">{{ t('audioPlayer.featured') }}</h2>
        <article class="spotlight">
          <div class="cover">
            <ArtworkImage v-if="cover(featured)" :src="cover(featured)" :ratio="1" alt="">
              <template #error><q-icon name="mdi-album" size="52px" /></template>
            </ArtworkImage>
            <q-icon v-else name="mdi-album" size="52px" />
          </div>
          <div class="spot-detail">
            <button type="button" class="spot-link" @click="emit('navigate-to-item', featured)">
              <strong class="ellipsis-2-lines">{{ featured.title }}</strong>
              <span class="ellipsis">{{ caption }}</span>
            </button>
            <div class="spot-actions">
              <q-btn
                flat
                round
                :icon="isFavorited ? 'mdi-check-circle' : 'mdi-plus-circle-outline'"
                :loading="toggling"
                :class="{ saved: isFavorited }"
                :aria-label="
                  t(isFavorited ? 'common.removeFromFavorites' : 'common.addToFavorites')
                "
                @click="toggle()"
              />
              <q-btn
                round
                unelevated
                color="white"
                text-color="dark"
                icon="mdi-play"
                :aria-label="t('common.play') + ' · ' + featured.title"
                @click="emit('play-item', featured)"
              />
            </div>
          </div>
        </article>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useFavorite } from 'src/composables/useFavorite'
import { getItemType, getMediaImageUrl } from 'src/composables/useMediaFormatters'
import ArtworkImage from 'src/components/ArtworkImage.vue'

const props = defineProps({ items: { type: Array, required: true }, loading: Boolean })
const emit = defineEmits(['navigate-to-item', 'play-item'])
const { t } = useI18n()
const groups = [
  { label: 'albums', params: { media_type: 'ALBUMS' } },
  { label: 'artists', params: { media_type: 'ARTISTS' } },
  { label: 'songs', params: { media_type: 'SONGS' } },
  {
    label: 'favorites',
    icon: 'mdi-heart-outline',
    params: { media_type: 'MUSIC', is_favorite: 'true' },
  },
]

const selection = computed(() => {
  const unique = new Map()
  for (const item of props.items) {
    if (item?.guid && !unique.has(item.guid)) unique.set(item.guid, item)
  }
  return [...unique.values()]
})
const featured = computed(() => selection.value.find((item) => cover(item)) || selection.value[0])
const picks = computed(() => selection.value.filter((item) => item !== featured.value).slice(0, 8))
const caption = computed(() => {
  const item = featured.value
  const type = item.music_type || getItemType(item)
  const kind = { artist: 'artistType', track: 'trackType', song: 'trackType' }[type] || 'albumType'
  const performer = kind === 'artistType' ? '' : item.artist || item.description
  return [t('audioPlayer.' + kind), performer, item.release_date?.slice(0, 4)]
    .filter(Boolean)
    .join(' · ')
})
const { isFavorited, toggling, checkStatus, toggle } = useFavorite(() => ({
  typePrefix: 'music',
  guid: featured.value?.guid,
}))
watch(
  () => featured.value?.guid,
  () => {
    isFavorited.value = false
    void checkStatus()
  },
  { immediate: true },
)

function cover(item) {
  return getMediaImageUrl(item, { preferBackdrop: false, fallback: null, width: 'w500' })
}
</script>

<style lang="scss" scoped>
.music-home {
  --tile-height: clamp(56px, 5vw, 78px);
  --inset: clamp(16px, 3.2vw, 74px);
  padding: clamp(14px, 2.3vw, 36px) var(--inset) clamp(16px, 1.4vw, 25px);
  background: linear-gradient(172deg, #11203581, transparent 70%);
  color: #fff;
}
.kinds {
  display: flex;
  align-items: center;
  gap: 9px;
  overflow: auto;
  scrollbar-width: none;
  padding-block: 4px;
  margin: 0 calc(-1 * var(--inset)) 18px;
  padding-inline: var(--inset);
  .q-btn {
    flex: none;
    background: #ffffff12;
    color: #f0f5ff;
    font-weight: 550;
  }
  .q-btn:first-child {
    background: #2084ee;
    color: white;
  }
  .has-icon span {
    margin-left: 6px;
  }
  :deep(.q-icon) {
    font-size: 20px;
  }
}
.quick-title {
  display: none;
}
.music-highlights > section {
  min-width: 0;
}
.quick-picks {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.quick-pick,
.spot-link {
  display: flex;
  text-align: left;
  color: inherit;
  font: inherit;
  border: none;
  padding: 0;
  cursor: pointer;
  transition: background 160ms ease;
  &:focus-visible {
    outline: 2px solid #6acbff;
    outline-offset: 2px;
  }
}
.quick-pick {
  align-items: center;
  gap: 12px;
  background: #ffffff11;
  border-radius: 9px;
  height: var(--tile-height);
  min-width: 0;
  overflow: hidden;
  font-weight: 600;
  line-height: 1.28;
  padding-right: 10px;
  &:hover {
    background: #ffffff21;
  }
  .q-img,
  > .q-icon {
    width: var(--tile-height);
    height: var(--tile-height);
    flex: none;
    background: #18273e;
  }
}
.spot-heading {
  font-size: clamp(20px, 2.1vw, 30px);
  font-weight: 700;
  letter-spacing: -0.025em;
  line-height: 1.24;
  margin: clamp(22px, 3vw, 36px) 0 14px;
}
.spotlight {
  display: grid;
  grid-template-columns: min(37%, 286px) minmax(0, 1fr);
  border-radius: 16px;
  overflow: hidden;
  background: linear-gradient(112deg, #27384e, #18212e 56%, #171e29);
}
.cover {
  display: grid;
  place-items: center;
  aspect-ratio: 1;
  background: #0c1729;
}
.spot-detail {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: clamp(8px, 2.6vw, 32px);
  padding: clamp(12px, 2.5vw, 40px);
}
.spot-link {
  flex-direction: column;
  min-width: 0;
  background: transparent;
  gap: 5px;
  strong {
    font-size: clamp(17px, 2.3vw, 38px);
    line-height: 1.15;
    letter-spacing: -0.025em;
  }
  span {
    font-size: clamp(12px, 1.3vw, 18px);
    max-width: 100%;
    color: #b8c5d6;
  }
  @media (hover: hover) {
    &:hover strong {
      text-decoration: underline;
    }
  }
}
.spot-actions {
  display: flex;
  align-items: center;
  gap: 20px;
  .q-btn {
    font-size: 18px;
  }
  .saved {
    color: #67d7ff;
  }
}
@media (min-width: 1080px) {
  .split {
    display: grid;
    grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
    gap: clamp(28px, 3vw, 64px);
    .quick-title {
      display: block;
    }
    .spot-heading {
      margin-top: 0;
      font-size: clamp(21px, 1.8vw, 30px);
    }
    .quick-picks {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .featured {
      display: flex;
      flex-direction: column;
    }
    .spotlight {
      flex: 1;
      grid-template-columns: min(44%, 290px) minmax(0, 1fr);
      align-items: center;
    }
    .cover {
      margin-left: clamp(16px, 1.4vw, 25px);
      border-radius: 12px;
      overflow: hidden;
    }
    .spot-detail {
      padding: clamp(20px, 2vw, 32px);
    }
    .spot-link strong {
      font-size: clamp(20px, 1.7vw, 34px);
    }
    .spot-link span {
      font-size: clamp(14px, 1.1vw, 18px);
    }
  }
}
@media (max-width: 899px) {
  .quick-picks {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .quick-pick {
    font-size: 13px;
    gap: 9px;
  }
}
@media (max-width: 599px) {
  .music-home {
    --tile-height: 51px;
  }
  .kinds {
    gap: 6px;
    .q-btn {
      font-size: 13px;
      padding-inline: clamp(8px, 2.7vw, 14px);
    }
    .q-btn:first-child,
    .has-icon {
      padding: 0;
      width: 38px;
      min-height: 38px;
    }
    .has-icon span {
      display: none;
    }
  }
  .quick-pick {
    font-size: 12px;
  }
  .spotlight {
    grid-template-columns: 39% minmax(0, 1fr);
    border-radius: 12px;
  }
  .spot-detail {
    justify-content: space-between;
  }
  .spot-actions {
    justify-content: space-between;
    margin-left: -6px;
    .q-btn {
      font-size: 14px;
    }
  }
  .cover {
    height: 100%;
    width: 100%;
    .q-img {
      height: 100%;
    }
  }
}
</style>
