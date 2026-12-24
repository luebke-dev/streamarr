<template>
  <q-dialog :model-value="true" @hide="emit('close')">
    <q-card dark class="list-dialog column no-wrap">
      <q-card-section class="row items-center no-wrap">
        <div class="col">
          <div class="text-h6">{{ t('listPage.addItemDialogTitle') }}</div>
          <div class="text-grey-5">{{ t('listPage.addItemDialogDesc') }}</div>
        </div>
        <q-btn round flat v-close-popup icon="mdi-close" :aria-label="t('common.close')" />
      </q-card-section>
      <q-card-section class="q-pt-none">
        <q-input
          v-model="query"
          outlined
          autofocus
          clearable
          :debounce="300"
          :label="t('common.search')"
          :loading="loading"
        >
          <template #prepend><q-icon name="mdi-magnify" /></template>
        </q-input>
      </q-card-section>
      <q-banner v-if="error" role="alert" class="bg-transparent">
        {{ t('listPage.failedToSearchItems') }}
        <template #action
          ><q-btn flat no-caps icon="mdi-refresh" :label="t('common.refresh')" @click="refresh"
        /></template>
      </q-banner>
      <q-list v-else-if="!loading && query?.trim()" separator class="scroll">
        <q-item v-if="!results.length" class="text-grey-5">{{
          t('listPage.noSearchResults')
        }}</q-item>
        <q-item v-for="item in results" :key="item.guid">
          <q-item-section avatar v-if="$q.screen.width > 370">
            <q-avatar rounded>
              <ArtworkImage v-if="item.art" :src="item.art" alt="" />
              <q-icon v-else name="mdi-playlist-play" />
            </q-avatar>
          </q-item-section>
          <q-item-section>
            <q-item-label class="result-title">{{ item.title }}</q-item-label>
            <q-item-label caption>{{ item.subtitle }}</q-item-label>
          </q-item-section>
          <q-item-section side>
            <q-btn
              flat
              no-caps
              :icon="item.added ? 'mdi-check' : 'mdi-plus'"
              :aria-label="
                t(item.added ? 'listPage.alreadyInList' : 'common.add') + ' · ' + item.title
              "
              :label="
                $q.screen.lt.sm
                  ? undefined
                  : t(item.added ? 'listPage.alreadyInList' : 'common.add')
              "
              :disable="item.added || !!adding"
              :loading="adding === item.guid"
              @click="add(item)"
            />
          </q-item-section>
        </q-item>
      </q-list>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import {
  useListsStore,
  listItemTypeFromSearchResult,
  mediaGuidFromSearchResult,
} from 'src/features/library/lists/lists'
import { getArtworkImageUrl } from 'src/shared/composables/useMediaFormatters'
import { useListTranslation } from 'src/features/library/lists/useListTranslation'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { posterUrl } from 'src/shared/utils/posterUrls'

const props = defineProps({ listGuid: { type: String, required: true } })
const emit = defineEmits(['added', 'close'])
const { t } = useI18n()
const { typeLabel } = useListTranslation()
const $q = useQuasar()
const store = useListsStore()
const query = ref('')
const adding = ref(null)
const { data, loading, error, refresh } = useAsyncResource(
  () => store.searchAddableItems(query.value),
  { watch: query, initial: [] },
)
const existing = computed(
  () =>
    new Set(
      store.getCurrentListItems.map(
        (row) => row.item_guid || row.media_item_guid || row.item_data?.guid,
      ),
    ),
)
const results = computed(() =>
  data.value.map((item) => {
    const guid = mediaGuidFromSearchResult(item)
    const type = listItemTypeFromSearchResult(item)
    const year = String(item.release_date || item.first_air_date || item.year || '').slice(0, 4)
    const image = item.poster_path || item.image || item.image_url || item.cover_url
    return {
      guid,
      type,
      title: item.title || item.name || t('listPage.unknownItem'),
      subtitle: [typeLabel(type), year].filter(Boolean).join(' · '),
      added: existing.value.has(guid),
      art: posterUrl(item, () => getArtworkImageUrl(image, { size: 'w185' })),
    }
  }),
)

async function add(item) {
  if (adding.value || item.added || !item.guid || !item.type) return
  adding.value = item.guid
  try {
    await store.addItemToList(props.listGuid, { item_type: item.type, item_guid: item.guid })
    emit('added')
    $q.notify({ type: 'positive', message: t('listPage.itemAddedToList') })
  } catch (error) {
    $q.notify({
      type: 'negative',
      message: error.response?.data?.detail || t('listPage.failedToAddItem'),
    })
  } finally {
    adding.value = null
  }
}
</script>
<style scoped>
.result-title {
  overflow-wrap: anywhere;
}
</style>
