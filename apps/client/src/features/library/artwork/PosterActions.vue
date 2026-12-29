<template>
  <q-dialog v-model="open" @hide="close">
    <q-card class="poster-preview q-pa-md" @click.stop @keydown.stop>
      <div class="row no-wrap items-start q-gutter-md">
        <div v-if="imageUrl" class="preview-art relative-position overflow-hidden">
          <ArtworkImage :src="imageUrl" :alt="title" class="full-width full-height" />
          <PosterBadges v-if="badges" :badges="badges" />
        </div>
        <div class="col">
          <div class="text-h6">{{ title }}</div>
          <div v-if="media.year" class="text-caption text-grey-5">{{ media.year }}</div>
          <p v-if="description" class="preview-summary q-mt-sm">{{ description }}</p>
        </div>
        <q-btn v-close-popup round flat dense icon="mdi-close" :aria-label="$t('common.close')" />
      </div>
      <q-separator class="q-my-md" />
      <div class="column items-start">
        <q-btn
          flat
          no-caps
          icon="mdi-information-outline"
          :label="$t('common.posterDetails')"
          @click="$emit('details')"
          v-close-popup
        />
        <q-btn
          v-if="userData"
          flat
          no-caps
          :icon="isFavorited ? 'mdi-heart' : 'mdi-heart-outline'"
          :loading="toggling"
          :aria-pressed="isFavorited"
          :label="$t(isFavorited ? 'common.removeFromFavorites' : 'common.addToFavorites')"
          @click="favorite"
        />
        <slot />
        <RecommendationOptOut
          v-if="userData"
          :guid="guid"
          :user-data="userData"
          with-label
          @changed="changed"
        />
      </div>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { computed, inject, onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useMediaUserData } from '../useMediaUserData'
import ArtworkImage from './ArtworkImage.vue'
import PosterBadges from './PosterBadges.vue'
import RecommendationOptOut from 'src/features/library/details/RecommendationOptOut.vue'

const open = defineModel({ type: Boolean, required: true })
const props = defineProps({
  guid: String,
  title: String,
  media: Object,
  badges: Object,
  imageUrl: String,
  library: { type: String, required: true },
})
const emit = defineEmits(['details', 'close'])
const q = useQuasar()
const { t } = useI18n()
const reload = inject('reloadPosterRows', null)
const {
  data: userData,
  favorite: { isFavorited, toggling, toggle },
  load,
} = useMediaUserData(
  () => props.guid,
  () => ({ typePrefix: props.library.toLowerCase(), guid: props.guid }),
  { includeDescription: true },
)
// PosterFrame mounts one dialog per item. Cached rows may have an older language or no text.
const loading = ref(true)
onMounted(async () => {
  await load()
  loading.value = false
})
const description = computed(() => {
  if (loading.value) return null
  if (userData.value && 'description' in userData.value) return userData.value.description
  return props.media.description || props.media.overview
})
let dirty = false
let closed = false
function changed(feedback) {
  if (feedback) userData.value = { ...userData.value, ...feedback }
  dirty = true
  if (closed) reload?.()
}
async function favorite() {
  if (toggling.value) return
  const was = isFavorited.value
  await toggle()
  if (isFavorited.value !== was) changed()
  else q.notify({ type: 'negative', message: t('common.error') })
}
function close() {
  closed = true
  emit('close')
  if (dirty) reload?.()
}
</script>
<style scoped>
.poster-preview {
  width: 480px;
  max-width: 94vw;
  border-radius: 16px;
}
.preview-art {
  container: poster / inline-size;
  width: 26%;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
}
.preview-summary {
  display: -webkit-box;
  -webkit-line-clamp: 5;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
