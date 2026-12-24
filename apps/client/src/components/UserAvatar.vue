<template>
  <q-avatar :size="size" class="user-avatar" aria-hidden="true">
    <img
      v-if="source && !failed"
      :src="source"
      alt=""
      referrerpolicy="no-referrer"
      @error="failed = true"
    />
    <span v-else>{{ getInitials(user) }}</span>
  </q-avatar>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { getInitials } from 'src/utils/userDisplay'

const props = defineProps({
  user: Object,
  size: { type: String, default: '36px' },
})
const failed = ref(false)
const source = computed(() => {
  const picture = props.user?.picture
  return /^(?:https:\/\/|data:image\/(?:jpeg|png|webp);base64,)/i.test(picture || '') ? picture : ''
})
watch(source, () => {
  failed.value = false
})
</script>

<style scoped>
.user-avatar {
  flex-shrink: 0;
  background: #182c45;
  box-shadow: inset 0 0 0 1px #8ac4ff33;
  color: #b6d9ff;
  font-weight: 650;
  letter-spacing: 0;
  user-select: none;
}
.user-avatar img {
  object-fit: cover;
}
.user-avatar span {
  font-size: 0.82em;
}
</style>
