<template>
  <q-badge
    v-if="age"
    :color="ageColor"
    text-color="white"
    class="age-badge absolute q--avoid-card-border"
  >
    {{ age }}
  </q-badge>
  <div
    v-if="source || badges?.resolution || badges?.hdr || badges?.format"
    class="file-badges q--avoid-card-border"
    :class="{ 'above-progress': inset && badges?.progress }"
    :aria-label="description || undefined"
    role="group"
  >
    <q-icon
      v-if="source"
      :name="source.icon"
      :color="source.color"
      size="14px"
      :aria-label="source.label"
      aria-hidden="false"
      role="img"
    />
    <span v-if="badges.resolution">{{ badges.resolution }}</span>
    <span v-if="badges.hdr">HDR</span>
    <span v-if="badges.format">{{ badges.format }}</span>
    <q-tooltip v-if="episodes.length">
      <div v-for="line in episodes" :key="line">{{ line }}</div>
    </q-tooltip>
  </div>
  <q-linear-progress
    v-if="badges?.progress"
    class="absolute-bottom"
    :class="{ 'inset-progress': inset }"
    color="primary"
    size="4px"
    :value="badges.progress / 100"
    :aria-label="t('common.posterProgress')"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({ badges: Object, contentRating: String, minAge: Number, inset: Boolean })
const { t } = useI18n()
const source = computed(() => {
  const { device, local, downloadable } = props.badges || {}
  if (device) {
    const complete = device === 'complete'
    return {
      icon: complete ? 'mdi-download-circle' : 'mdi-download-circle-outline',
      color: 'teal-3',
      label: t(complete ? 'common.onDevice' : 'common.partlyOnDevice'),
    }
  }
  if (local)
    return {
      icon: 'mdi-check-circle',
      color: 'green-4',
      label: t(downloadable ? 'common.mixedSources' : 'common.onServer'),
    }
  return downloadable
    ? { icon: 'mdi-cloud-download-outline', color: 'light-blue-3', label: t('common.onDemand') }
    : null
})
const episodes = computed(() =>
  Object.entries(props.badges?.resolution_counts || {}).map(([quality, count]) =>
    t('common.episodesAtQuality', { quality, count }, count),
  ),
)
const description = computed(() => {
  const { resolution, hdr, format } = props.badges || {}
  return [source.value?.label, resolution, hdr && 'HDR', format, ...episodes.value]
    .filter(Boolean)
    .join(' · ')
})
const minimum = computed(() => props.badges?.min_age ?? props.minAge)
const age = computed(() => {
  if (props.badges?.hide_age) return null
  return (
    props.badges?.content_rating ||
    props.contentRating ||
    (minimum.value != null ? `${minimum.value}+` : null)
  )
})
const ageColor = computed(() => {
  if (minimum.value == null) return 'grey-8'
  if (minimum.value >= 18) return 'red-9'
  if (minimum.value >= 16) return 'deep-orange-8'
  if (minimum.value >= 12) return 'amber-8'
  if (minimum.value >= 6) return 'teal-7'
  return 'green-8'
})
</script>

<style scoped>
.age-badge,
.file-badges {
  border-radius: 6px;
}
.file-badges {
  position: absolute;
  left: 7px;
  max-width: calc(100% - 14px);
  flex-wrap: wrap;
  bottom: 9px;
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 3px 6px;
  background: rgba(8, 11, 16, 0.86);
  color: white;
  line-height: 1.2;
  font-size: 11px;
  font-weight: 600;
}
.inset-progress {
  left: 7px;
  right: 7px;
  bottom: 5px;
  width: auto;
  border-radius: 2px;
  background: #000a;
  box-shadow: 0 0 0 1px #0005;
  pointer-events: none;
}
.file-badges.above-progress {
  bottom: 14px;
}
.age-badge {
  top: 8px;
  right: 8px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.5px;
}
/* The same rules also fit a narrow portrait cover or an episode thumbnail. */
@container poster (width < 135px) {
  .age-badge {
    top: 4px;
    right: 4px;
    font-size: 10px;
    padding: 2px 4px;
    max-width: calc(100% - 8px);
    overflow: hidden;
  }
  .file-badges {
    left: 4px;
    bottom: 6px;
    max-width: calc(100% - 8px);
    gap: 2px 4px;
    padding: 2px 4px;
    font-size: 10px;
    overflow-wrap: anywhere;
  }
}
</style>
