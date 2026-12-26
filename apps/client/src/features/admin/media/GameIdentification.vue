<template>
  <div v-if="link" class="row items-center q-gutter-sm">
    <q-icon name="mdi-check-circle" color="positive" size="20px" />
    <a class="text-primary" :href="link.url" rel="noopener noreferrer" target="_blank">
      IGDB · {{ link.provider_id }} <q-icon name="mdi-open-in-new" />
    </a>
  </div>
  <div v-else>
    <form class="row items-center q-col-gutter-sm" @submit.prevent="search">
      <q-input
        v-model="query"
        class="col"
        outlined
        dense
        dark
        maxlength="200"
        :disable="busy"
        :label="t('game.searchForGames')"
      />
      <div>
        <q-btn
          color="primary"
          icon="mdi-magnify"
          type="submit"
          :aria-label="t('game.searchIGDB')"
          :loading="searching"
          :disable="busy || !query.trim()"
        />
      </div>
    </form>
    <div v-if="errorKey" class="q-mt-sm text-negative" role="alert">{{ t(errorKey) }}</div>
    <p v-else-if="results?.length === 0" class="q-mt-sm text-grey-5" role="status">
      {{ t('game.noMatch') }}
    </p>
    <q-list v-if="results?.length" separator dark class="q-mt-sm">
      <q-item v-for="match in results" :key="match.provider_id" class="q-px-none">
        <q-item-section>
          <q-item-label class="text-weight-medium">{{ match.title }}</q-item-label>
          <q-item-label caption lines="3">{{ context(match) }}</q-item-label>
        </q-item-section>
        <q-item-section side>
          <q-btn
            no-caps
            flat
            color="primary"
            :label="t('game.linkIGDB')"
            :loading="saving === match.provider_id"
            :disable="busy"
            @click="linkGame(match)"
          />
        </q-item-section>
      </q-item>
    </q-list>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { identifyGame, searchIGDBMatches } from 'src/features/library/mediaService'
import { mediaReleaseYear } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['media-updated'])
const { t } = useI18n()
const link = computed(() => props.item.external_links?.find((l) => l.provider === 'igdb'))
const query = ref(props.item.title || '')
const results = ref(null)
const errorKey = ref('')
const searching = ref(false)
const saving = ref(null)
const busy = computed(() => searching.value || saving.value !== null)

function context(match) {
  return [mediaReleaseYear(match), ...(match.platforms || []), `IGDB #${match.provider_id}`]
    .filter(Boolean)
    .join(' · ')
}

async function search() {
  if (busy.value || !query.value.trim()) return
  searching.value = true
  results.value = null
  errorKey.value = ''
  try {
    results.value = await searchIGDBMatches(props.item.guid, query.value.trim())
  } catch {
    errorKey.value = 'game.igdbUnavailable'
  } finally {
    searching.value = false
  }
}

async function linkGame(match) {
  if (busy.value) return
  saving.value = match.provider_id
  errorKey.value = ''
  try {
    await identifyGame(props.item.guid, match.provider_id)
    results.value = null
    emit('media-updated')
  } catch (error) {
    errorKey.value = error.response?.status === 409 ? 'game.igdbConflict' : 'game.igdbUnavailable'
  } finally {
    saving.value = null
  }
}
</script>
