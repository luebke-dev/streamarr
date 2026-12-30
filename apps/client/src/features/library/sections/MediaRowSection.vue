<template>
  <div v-if="visible" class="section-container">
    <div class="section-header" :class="{ 'with-actions': $slots.actions }">
      <h4 class="section-title">{{ title }}</h4>
      <slot name="actions" />
    </div>

    <div class="media-row">
      <div v-if="loading" class="media-scrollable-row" aria-busy="true">
        <div v-for="i in 8" :key="i" class="media-item" aria-hidden="true">
          <q-skeleton type="rect" class="rounded-borders" style="aspect-ratio: 2/3; height: auto" />
        </div>
      </div>

      <div v-else-if="items.length === 0 && emptyText" class="media-row-placeholder">
        <div class="placeholder-content">
          <q-icon :name="emptyIcon" size="2em" color="grey-5" />
          <p class="text-grey-5 q-mt-sm">{{ emptyText }}</p>
        </div>
      </div>

      <div v-else class="media-scrollable-row" @scroll.passive="revealAhead">
        <div
          v-for="(item, index) in items"
          :key="item.guid || getResultKey(item)"
          class="media-item"
          :class="{ 'media-item--square': isSquarePoster(cardType(item)) }"
        >
          <slot v-if="index < renderLimit" name="item" :item="item">
            <PosterCard
              :media="item"
              :type="cardType(item)"
              :title="item.title"
              :couch-id="String(item.guid || getResultKey(item))"
              :aria-current="currentGuid && item.guid === currentGuid ? 'page' : undefined"
              :friend-watchers="item.friend_watchers"
              :data-tv-play="playableId(item) ? '' : undefined"
              @tv-play="play(item)"
              :image-url="getPosterUrl(item)"
              :rating="item.rating"
              :content-rating="item.content_rating"
              :min-age="item.min_age"
              style="margin-bottom: 0"
              class="genre-media-card"
              @click="$emit('item-click', item)"
            />
            <PosterCaption :item="item" :subtitle="getItemSubtitle(item)" />
          </slot>
          <slot v-if="index < renderLimit" name="caption" :item="item" />
        </div>
        <div
          v-if="seeAllFilters && items.length"
          class="media-item"
          :class="{ 'media-item--square': isSquarePoster(lastItemType) }"
        >
          <PosterCard
            v-if="renderLimit >= items.length"
            class="see-all-card"
            :type="lastItemType"
            :title="`${$t('common.seeAll')} · ${title}`"
            :couch-id="seeAllId"
            @click="viewAll"
          >
            <template #artwork>
              <div class="see-all-content absolute-full column flex-center">
                <q-icon name="mdi-arrow-right" size="1.75em" />
                <span>{{ $t('common.seeAll') }}</span>
              </div>
            </template>
          </PosterCard>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Screen } from 'quasar'
import { controllerReturnTarget } from 'src/shared/navigation/useCouchMode'
import PosterCaption from 'src/features/library/artwork/PosterCaption.vue'
import PosterCard from 'src/features/library/artwork/PosterCard.vue'
import { useMediaTypeMapping } from 'src/features/library/useMediaTypeMapping'
import { useMediaSection } from 'src/features/library/home/useMediaSection'
import { buildSearchQueryParams } from 'src/features/library/home/useSectionData'
import { isSquarePoster, libraryForType } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({
  title: { type: String, required: true },
  currentGuid: String,
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  seeAllFilters: { type: Object, default: null },
  emptyText: { type: String, default: null },
  emptyIcon: { type: String, default: 'mdi-inbox-outline' },
})

const emit = defineEmits(['item-click', 'play-item'])
const router = useRouter()
const seeAllId = computed(() => 'see-all:' + props.title)

function viewAll() {
  router.push(`/search?${buildSearchQueryParams(props.seeAllFilters)}`)
}

// Keep every slot's width for native scrolling, but mount cards, actions and
// artwork observers only a few steps ahead of the finger or gamepad focus.
const returnTarget = controllerReturnTarget()?.item
const returnIndex = computed(() => {
  if (!returnTarget) return -1
  if (props.seeAllFilters && returnTarget === seeAllId.value) return props.items.length
  return props.items.findIndex((item) => (item.guid || getResultKey(item)) === returnTarget)
})
const scrolledPast = ref(0)
const minPosterWidth = 150
const renderLimit = computed((previous = 0) =>
  Math.max(
    previous,
    returnIndex.value + 2,
    scrolledPast.value + Math.ceil(Screen.width / minPosterWidth) + 3,
  ),
)
function revealAhead({ currentTarget: row }) {
  if (renderLimit.value >= props.items.length || !row.scrollWidth) return
  // An average width falls behind when many portraits precede a run of albums.
  const first = Math.ceil(Math.abs(row.scrollLeft) / minPosterWidth)
  scrolledPast.value = Math.max(scrolledPast.value, first)
}

function playableId(item) {
  const guid = item.guid || (item.in_library && item.id)
  if (!guid) return
  const type = (item.media_type || item.type || '').toUpperCase()
  if (['GAME', 'GAMES'].includes(type) && item.availability_status !== 'available') return
  if (
    libraryForType(type) !== 'MUSIC' &&
    !['GAME', 'GAMES', 'MOVIE', 'MOVIES', 'SHOW', 'SHOWS', 'EPISODE', 'EPISODES'].includes(type)
  )
    return
  return guid
}
function play(item) {
  const guid = playableId(item)
  if (guid) emit('play-item', item.guid ? item : { ...item, guid })
}

const { getItemType, getPosterUrl, getItemSubtitle } = useMediaSection()
const { getResultKey } = useMediaTypeMapping()
const cardType = (item) => getItemType(item?.media_item || item)
const lastItemType = computed(() => cardType(props.items.at(-1)))

// Hide entirely when there is no content and no placeholder configured
const visible = computed(() => props.loading || props.items.length > 0 || !!props.emptyText)
</script>

<style scoped>
.genre-media-card[aria-current='page'] {
  outline: 2px solid var(--q-primary);
  outline-offset: 2px;
}

.with-actions {
  flex-wrap: wrap;
  gap: 8px 16px;
}
.see-all-card {
  margin-bottom: 0;
}
.see-all-content {
  gap: 0.9em;
  padding: 0.75em;
  color: white;
  font-size: clamp(0.95rem, 1.15vw, 1.15rem);
  font-weight: 600;
  text-align: center;
  background: linear-gradient(155deg, #ffffff0a, transparent);
}
.see-all-content .q-icon {
  width: 2em;
  height: 2em;
  border: 1px solid #ffffff40;
  border-radius: 50%;
  background: #ffffff0d;
}
.see-all-card:is(:hover, :focus-visible, [data-tv-focus]) .q-icon {
  background: color-mix(in srgb, var(--q-primary) 60%, #111);
  border-color: #ffffff80;
}
</style>
