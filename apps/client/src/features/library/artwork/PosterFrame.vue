<template>
  <q-card
    ref="card"
    class="poster-frame"
    v-touch-hold="actionGuid ? openActions : undefined"
    :aria-keyshortcuts="actionGuid ? 'Shift+F10' : undefined"
    @contextmenu="openActions"
    @keydown.shift.f10="openActions"
    @click.capture="guardRelease"
  >
    <slot :badges="badges" />
    <!-- Continue positions its own badges inside the live preview, above its caption. -->
    <PosterBadges
      v-if="
        !continueCard && (badges || (!catalogItem && (media || contentRating || minAge != null)))
      "
      :badges="badges"
      :content-rating="contentRating || media?.content_rating"
      :min-age="minAge ?? media?.min_age"
    />
    <PosterActions
      v-if="actionsOpen !== null && actionGuid"
      :key="actionGuid"
      v-model="actionsOpen"
      :guid="actionGuid"
      :badges="badges"
      :media="media"
      :title="title"
      :image-url="imageUrl"
      :library="actionLibrary"
      @details="emit('details')"
      @close="actionsOpen = null"
    >
      <slot name="actions" />
    </PosterActions>
  </q-card>
</template>

<script setup>
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { TouchHold as vTouchHold } from 'quasar'
import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import { localMediaGuid, isMediaGuid } from 'src/shared/utils/posterUrls'
import { usePosterBadges } from './usePosterBadges'
import PosterBadges from './PosterBadges.vue'

const PosterActions = defineAsyncComponent(() => import('./PosterActions.vue'))
const props = defineProps({
  media: Object,
  badgeMedia: Object,
  contentRating: String,
  minAge: Number,
  imageUrl: String,
  title: String,
  continueCard: Boolean,
  actionsDisabled: Boolean,
})
const emit = defineEmits(['details'])
const card = ref(null)
const badges = usePosterBadges(card, () => props.badgeMedia || props.media, props.continueCard)
const catalogItem = computed(() => isMediaGuid(localMediaGuid(props.media)))
const actionLibrary = computed(() => {
  const item = props.media
  return libraryForType(item?.media_type || item?.type || item?.item_type)
})
const actionGuid = computed(() =>
  !props.actionsDisabled && actionLibrary.value && catalogItem.value
    ? localMediaGuid(props.media)
    : null,
)
// Keep the dialog mounted during its closing transition. Null unloads the preview after @hide.
const actionsOpen = ref(null)
watch(actionGuid, () => {
  actionsOpen.value = null
})
function openActions(event) {
  if (!actionGuid.value) return
  event.preventDefault?.()
  actionsOpen.value = true
}
function guardRelease(event) {
  // Some touch browsers dispatch a click on release even after a long press.
  if (!actionsOpen.value || event.target.closest('.poster-preview')) return
  event.preventDefault()
  event.stopImmediatePropagation()
}
</script>

<style scoped>
.poster-frame {
  position: relative;
  container: poster / inline-size;
}
</style>
