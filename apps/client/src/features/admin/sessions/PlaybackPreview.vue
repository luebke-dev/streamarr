<template>
  <div class="frame">
    <q-icon :name="icon" color="teal-4" size="24px" />
    <LiveGamePreview
      v-if="row.preview_ticket"
      :session-id="row.session_id"
      :ticket="row.preview_ticket"
    />
    <img v-else-if="url" alt="" :src="url" />
  </div>
</template>
<script setup>
import { ref, watch, onUnmounted } from 'vue'
import LiveGamePreview from 'src/features/gaming/sessions/LiveGamePreview.vue'
import { playbackScene } from 'src/features/admin/system/systemAdminService'
const props = defineProps({
  row: { type: Object, required: true },
  icon: { type: String, required: true },
})
const url = ref(null)
function replace(next) {
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = next
}
watch(
  [
    () => (props.row.kind === 'pip' ? props.row.session_id : props.row.player_id),
    () => Math.floor((props.row.position || 0) / 10),
  ],
  async ([id], previous, cleanup) => {
    if (id !== previous?.[0]) replace(null)
    if (
      !id ||
      document.hidden ||
      !['movie', 'movies', 'episode', 'episodes', 'video'].includes(
        props.row.content_type?.toLowerCase(),
      )
    )
      return
    const controller = new AbortController()
    cleanup(() => controller.abort())
    try {
      const next = await playbackScene(id, controller.signal, props.row.kind === 'pip')
      if (controller.signal.aborted) {
        if (next) URL.revokeObjectURL(next)
        return
      }
      replace(next)
    } catch {
      if (!controller.signal.aborted) replace(null)
    }
  },
  { immediate: true },
)
onUnmounted(() => replace(null))
</script>
<style scoped>
.frame {
  position: relative;
  display: grid;
  place-items: center;
  overflow: hidden;
  background: #10171a;
  width: clamp(64px, 9vw, 116px);
  aspect-ratio: 16/9;
  border-radius: 6px;
}
.frame img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: contain;
}
</style>
