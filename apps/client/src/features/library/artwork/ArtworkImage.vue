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
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'

const props = defineProps({ src: String })
const emit = defineEmits(['error'])
const image = ref(null)
const failed = ref(false)
watch(
  () => props.src,
  () => {
    failed.value = false
  },
)
const visible = ref(typeof IntersectionObserver === 'undefined' || !props.src?.startsWith('/api/'))
const url = usePosterSource(
  () => (visible.value ? props.src : null),
  () => {
    failed.value = true
    emit('error')
  },
)

// Authenticated images are fetched as blobs, so native loading="lazy" alone
// cannot defer requests for cards outside a long carousel.
let observer
onMounted(() => {
  const el = image.value?.$el
  if (visible.value || !el) {
    visible.value = true
    return
  }
  observer = new IntersectionObserver(
    ([entry]) => {
      if (entry.isIntersecting) {
        visible.value = true
        observer.disconnect()
      }
    },
    { rootMargin: '400px' },
  )
  observer.observe(el)
})
onBeforeUnmount(() => observer?.disconnect())
</script>
