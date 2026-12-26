<template>
  <div :data-tv-row="rowKey" :class="{ 'section-placeholder': !ready }">
    <slot v-if="ready" />
  </div>
</template>

<script setup>
import { computed, watch } from 'vue'
import { useIntersection } from 'quasar'
import { controllerReturnTarget } from 'src/shared/navigation/useCouchMode'

const props = defineProps({ eager: Boolean, rowKey: String })
const emit = defineEmits(['reveal'])
const returning = controllerReturnTarget()?.row
const eager = computed(
  () =>
    props.eager ||
    typeof IntersectionObserver === 'undefined' ||
    (returning && (returning === props.rowKey || returning.startsWith(props.rowKey + '/'))),
)
const { isIntersecting } = useIntersection(() => ({
  once: true,
  rootMargin: '240px 0px',
  disabled: eager.value,
}))
const ready = computed(() => eager.value || isIntersecting.value)
watch(
  ready,
  (visible) => {
    if (visible) emit('reveal')
  },
  { immediate: true },
)
</script>
