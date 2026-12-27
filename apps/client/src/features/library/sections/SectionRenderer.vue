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
</template>

<script setup>
import { computed } from 'vue'
import DeferredSection from './DeferredSection.vue'
import { getSectionComponent } from './sectionRegistry'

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
})

defineEmits(['navigate-to-item', 'play-item'])

const sectionComponent = computed(() => getSectionComponent(props.section.section_type))
</script>
