<template>
  <q-img ref="image" :src="url" @error="$emit('error', $event)">
    <template v-if="failed && $slots.error" #default>
      <slot name="error" />
    </template>
    <template v-for="(_, name) in failed && $slots.error ? {} : $slots" #[name]="scope">
      <slot :name="name" v-bind="scope || {}" />
    </template>
  </q-img>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useIntersection } from 'quasar'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'

const props = defineProps({ src: String, eager: Boolean })
const emit = defineEmits(['error'])
const image = ref(null)
const failed = ref(false)
watch(
  () => props.src,
  () => {
    failed.value = false
  },
)
// Authenticated images use blobs, so loading="lazy" alone cannot defer them.
// Quasar pools observers for every poster sharing this margin.
const immediate = computed(
  () =>
    props.eager || typeof IntersectionObserver === 'undefined' || !props.src?.startsWith('/api/'),
)
const { isIntersecting } = useIntersection(() => ({
  target: image,
  disabled: immediate.value,
  rootMargin: '400px',
  once: true,
}))
const url = usePosterSource(
  () => (immediate.value || isIntersecting.value ? props.src : null),
  () => {
    failed.value = true
    emit('error')
  },
)
</script>
