<template>
  <q-dialog :model-value="true" @hide="close">
    <q-card class="poster-preview q-pa-md" @click.stop @keydown.stop>
      <div class="row no-wrap items-start q-gutter-md">
        <ArtworkImage v-if="imageUrl" :src="imageUrl" :alt="title" class="preview-art" />
        <div class="col">
          <div class="text-h6">{{ title }}</div>
          <div v-if="media.year" class="text-caption text-grey-5">{{ media.year }}</div>
          <p class="preview-summary q-mt-sm">{{ media.overview || media.description }}</p>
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
          v-if="ready"
          flat
          no-caps
          :icon="isFavorited ? 'mdi-heart' : 'mdi-heart-outline'"
          :loading="toggling"
          :aria-pressed="isFavorited"
          :label="$t(isFavorited ? 'common.removeFromFavorites' : 'common.addToFavorites')"
          @click="favorite"
        />
        <RecommendationButton :guid="guid" with-label @changed="changed" />
      </div>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { inject, onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useFavorite } from 'src/composables/useFavorite'
import ArtworkImage from './ArtworkImage.vue'
import RecommendationButton from './RecommendationButton.vue'

const props = defineProps({
  guid: String,
  title: String,
  media: Object,
  imageUrl: String,
  type: String,
})
const emit = defineEmits(['details', 'close'])
const q = useQuasar()
const { t } = useI18n()
const reload = inject('reloadPosterRows', null)
const { isFavorited, toggling, checkStatus, toggle } = useFavorite(() => ({
  typePrefix: props.type === 'show' ? 'shows' : 'movies',
  guid: props.guid,
}))
const ready = ref(false)
let dirty = false
let closed = false
onMounted(async () => {
  ready.value = await checkStatus()
})
function changed() {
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
