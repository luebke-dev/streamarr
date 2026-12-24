<template>
  <div class="person-page section-container">
    <MediaLoadingState v-if="!person && loading" />
    <div v-else-if="!person" class="flex flex-center column q-py-xl">
      <q-icon name="mdi-alert-circle" size="48px" color="negative" class="q-mb-md" />
      <p role="alert">{{ $t('person.loadFailed') }}</p>
      <q-btn flat icon="mdi-arrow-left" :label="$t('common.back')" @click="$router.back()" />
    </div>

    <template v-else>
      <q-btn
        flat
        dense
        no-caps
        icon="mdi-arrow-left"
        :label="$t('common.back')"
        class="person-back"
        @click="$router.back()"
      />

      <header class="person-header">
        <div class="person-photo-container">
          <ArtworkImage
            v-if="person.profile_path"
            :src="getTmdbImageUrl(person.profile_path, 'w342')"
            :ratio="2 / 3"
            alt=""
            @error="photoFailed = true"
          />
          <q-icon
            v-if="!person.profile_path || photoFailed"
            name="mdi-account"
            size="0.62em"
            color="grey-6"
            class="absolute-center"
          />
        </div>

        <div class="person-heading">
          <h1>{{ person.name }}</h1>
          <div v-if="department" class="person-department">{{ department }}</div>
          <div class="person-facts">
            <span v-if="person.birthday">
              <q-icon name="mdi-cake-variant-outline" />
              <span>
                {{ formatAirDate(person.birthday, locale) }}
                <template v-if="person.deathday">
                  – {{ formatAirDate(person.deathday, locale) }}</template
                >
                <template v-else-if="age"> ({{ age }})</template>
              </span>
            </span>
            <span v-if="person.place_of_birth">
              <q-icon name="mdi-map-marker-outline" />
              <span>{{ person.place_of_birth }}</span>
            </span>
          </div>
        </div>
      </header>

      <q-tabs
        v-if="tabs.length"
        :model-value="activeTab"
        dense
        no-caps
        inline-label
        align="left"
        active-color="white"
        indicator-color="primary"
        class="person-tabs"
        :aria-label="person.name"
        @update:model-value="selectedTab = $event"
      >
        <q-tab
          v-for="tab in tabs"
          :key="tab.name"
          :name="tab.name"
          :id="'person-tab-' + tab.name"
          :label="tab.label"
          aria-controls="person-panel"
        >
          <span v-if="tab.items" class="tab-count">{{ tab.items.length }}</span>
        </q-tab>
      </q-tabs>

      <div
        v-if="creditsError || importError"
        role="alert"
        class="row items-center q-gutter-sm q-mb-md"
      >
        <span>{{ $t(importError ? 'person.importFailed' : 'person.creditsFailed') }}</span>
        <q-btn flat no-caps dense icon="mdi-refresh" :label="$t('common.refresh')" @click="retry" />
      </div>
      <div
        v-else-if="pending || (creditsLoading && !hasCredits)"
        role="status"
        class="row items-center q-mb-md text-grey-5"
      >
        <q-spinner size="18px" class="q-mr-sm" />
        {{ $t(pending ? 'person.importingFilmography' : 'person.loadingCredits') }}
      </div>

      <div
        v-if="activeTab"
        id="person-panel"
        role="tabpanel"
        :aria-labelledby="'person-tab-' + activeTab"
      >
        <SearchGrid
          v-if="activeTab !== 'info'"
          :key="activeTab"
          class="results-grid credits-grid"
          :items="groups[activeTab]"
          :card-type="getCardType"
          v-slot="{ item }"
        >
          <div :key="item.guid" class="credit-item">
            <PosterCard
              :media="item"
              :type="getCardType(item)"
              :title="item.title || '—'"
              :image-url="getPosterUrl(item)"
              :subtitle="item.credit"
              :couch-id="item.guid"
              @click="$router.push('/media/' + item.guid)"
            />
            <PosterCaption :item="item" :credit="item.credit" />
          </div>
        </SearchGrid>

        <div v-else class="person-info">
          <div v-if="links.length" class="person-links">
            <q-btn
              v-for="link in links"
              :key="link.href"
              :label="link.display_name"
              :href="link.href"
              target="_blank"
              rel="noopener noreferrer"
              icon-right="mdi-open-in-new"
              no-caps
              outline
              dense
            />
          </div>
          <template v-if="person.biography">
            <h2 class="section-title">{{ $t('person.biography') }}</h2>
            <p class="person-biography">{{ person.biography }}</p>
          </template>
        </div>
      </div>

      <div
        v-if="!hasCredits && !pending && !creditsLoading && !creditsError && !importError"
        class="text-grey-5 q-py-lg"
      >
        {{ $t('person.noCredits') }}
        <q-btn
          v-if="needsImport"
          flat
          dense
          no-caps
          icon="mdi-refresh"
          :label="$t('person.refreshFilmography')"
          @click="retry"
        />
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import MediaLoadingState from 'src/shared/components/MediaLoadingState.vue'
import PosterCard from 'src/features/library/artwork/PosterCard.vue'
import PosterCaption from 'src/features/library/artwork/PosterCaption.vue'
import SearchGrid from 'src/features/search/SearchGrid.vue'
import { safeExternalHref } from 'src/features/library/details/useExternalLinks'
import { getTmdbImageUrl, formatAirDate } from 'src/shared/composables/useMediaFormatters'
import { useMediaTypeMapping } from 'src/features/library/useMediaTypeMapping'
import { usePersonFilmography } from 'src/features/library/people/usePersonFilmography'

const { t, te, locale } = useI18n()
const route = useRoute()
const { getCardType, getPosterUrl } = useMediaTypeMapping()
const selectedTab = ref(null)
const photoFailed = ref(false)
const guid = computed(() => route.params.guid)
const {
  person,
  loading,
  creditsLoading,
  creditsError,
  importError,
  needsImport,
  pending,
  groups,
  retry,
} = usePersonFilmography(guid)

watch(guid, () => {
  selectedTab.value = null
})
watch(
  () => person.value?.profile_path,
  () => {
    photoFailed.value = false
  },
)

const department = computed(() => {
  const name = person.value?.known_for_department
  const key = 'person.departments.' + name
  return name && te(key) ? t(key) : name
})

const links = computed(() =>
  (person.value?.external_links || [])
    .map((link) => ({ ...link, href: safeExternalHref(link.url) }))
    .filter((link) => link.href),
)

const hasCredits = computed(() => Boolean(groups.value.movies.length || groups.value.shows.length))
const tabs = computed(() => {
  const available = []
  for (const [name, items] of Object.entries(groups.value)) {
    if (items.length) available.push({ name, label: t('person.' + name), items })
  }
  if (person.value?.biography || links.value.length) {
    available.push({ name: 'info', label: t('person.info') })
  }
  return available
})

// Prefer credits as soon as they arrive, unless the viewer explicitly chose a tab.
const activeTab = computed(
  () => tabs.value.find((tab) => tab.name === selectedTab.value)?.name || tabs.value[0]?.name,
)

const age = computed(() => {
  if (!person.value?.birthday || person.value?.deathday) return null
  const birth = new Date(person.value.birthday)
  const now = new Date()
  const month = now.getMonth() - birth.getUTCMonth()
  const beforeBirthday = month < 0 || (month === 0 && now.getDate() < birth.getUTCDate())
  return now.getFullYear() - birth.getUTCFullYear() - Number(beforeBirthday)
})
</script>

<style lang="scss" scoped>
.person-page {
  padding-top: clamp(12px, 2vw, 28px);
  color: white;
}

.person-back {
  margin-bottom: 16px;
}

.person-header {
  --portrait-width: clamp(78px, 23vw, 148px);
  display: grid;
  grid-template-columns: var(--portrait-width) minmax(0, 1fr);
  gap: clamp(14px, 2.5vw, 32px);
  align-items: center;
  margin-bottom: clamp(14px, 2vw, 28px);
}

.person-photo-container {
  position: relative;
  line-height: 0;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  border-radius: 12px;
  background: #222;
  font-size: var(--portrait-width);
}

.person-heading {
  overflow-wrap: anywhere;
  h1 {
    font-size: clamp(1.45rem, 3.2vw, 3.2rem);
    font-weight: 650;
    line-height: 1.12;
    letter-spacing: -0.025em;
    margin: 0;
  }
}

.person-department {
  margin-top: 6px;
  font-size: clamp(0.95rem, 1.3vw, 1.2rem);
  color: #dedede;
}

.person-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 20px;
  font-size: clamp(0.85rem, 1.05vw, 1rem);
  color: #bbb;
  &:not(:empty) {
    margin-top: 10px;
  }
  > span {
    display: flex;
    gap: 6px;
    align-items: baseline;
    min-width: 0;
  }
  .q-icon {
    align-self: flex-start;
    font-size: 1.2em;
    margin-top: 0.13em;
  }
}

.person-tabs {
  margin-bottom: 20px;
  border-bottom: 1px solid #ffffff26;
  color: #ccc;
  :deep(.q-tab) {
    padding: 0 clamp(7px, 1.4vw, 20px);
    min-height: 44px;
    min-width: auto;
  }
}
.tab-count {
  margin-left: 6px;
  font-variant-numeric: tabular-nums;
  color: #aaa;
  font-size: 0.88em;
}
.credit-item {
  min-width: 0;
}
.person-info {
  max-width: 76ch;
}
.person-links {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 22px;
  .q-btn {
    padding-inline: 12px;
  }
}
.person-biography {
  font-size: 1rem;
  margin: 12px 0 0;
  white-space: pre-line;
  line-height: 1.7;
  overflow-wrap: anywhere;
  color: #ddd;
}

@media (max-height: 700px) {
  .person-page {
    padding-top: 6px;
  }
  .person-back,
  .person-header {
    margin-bottom: 8px;
  }
  .person-tabs {
    margin-bottom: 12px;
  }
}
@media (max-height: 500px) and (orientation: landscape) {
  .person-header {
    --portrait-width: clamp(62px, 20vh, 96px);
  }
  .person-heading h1 {
    font-size: 1.4rem;
  }
  .person-facts:not(:empty) {
    margin-top: 4px;
  }
  .person-department {
    margin-top: 2px;
  }
}
</style>
