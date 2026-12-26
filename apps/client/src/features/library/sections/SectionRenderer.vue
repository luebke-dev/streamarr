<template>
  <DeferredSection
    v-if="section.is_enabled && sectionComponent"
    class="section-renderer"
    :row-key="section.guid"
    :eager="eager"
  >
    <component
      :is="sectionComponent"
      :section="section"
      :media-type="mediaType"
      @navigate-to-item="$emit('navigate-to-item', $event)"
      @play-item="$emit('play-item', $event)"
    />
  </DeferredSection>
  <div v-else-if="editMode && !section.is_enabled" class="section-disabled-placeholder">
    <q-icon :name="sectionTypeIcon" size="2em" color="grey-7" />
    <span class="text-grey-6">{{ section.title || section.section_type }}</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import DeferredSection from './DeferredSection.vue'
import { getSectionComponent, getSectionIcon } from './sectionRegistry'

const props = defineProps({
  section: {
    type: Object,
    required: true,
  },
  mediaType: {
    type: String,
    default: null,
  },
  eager: Boolean,
  editMode: {
    type: Boolean,
    default: false,
  },
})

defineEmits(['navigate-to-item', 'play-item'])

const sectionComponent = computed(() => getSectionComponent(props.section.section_type))
const sectionTypeIcon = computed(() => getSectionIcon(props.section.section_type))
</script>

<style lang="scss" scoped>
.section-disabled-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 120px;
  padding: 24px;
}
</style>
