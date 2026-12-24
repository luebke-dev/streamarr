<template>
  <div class="identity" :class="{ compact }">
    <component
      :is="titleId ? 'button' : 'span'"
      :type="titleId ? 'button' : undefined"
      class="track-title"
      :class="compact ? 'ellipsis' : 'ellipsis-2-lines'"
      :title="title"
      @click="open(titleId)"
      >{{ title }}</component
    >
    <div v-if="credits.length" class="credits">
      <template v-for="({ guid, name, kind }, index) in credits" :key="kind">
        <span v-if="index" aria-hidden="true">·</span>
        <component
          :is="guid ? 'button' : 'span'"
          :type="guid ? 'button' : undefined"
          :class="['ellipsis', kind]"
          :title="name"
          @click="open(guid)"
          >{{ name }}</component
        >
      </template>
    </div>
    <span v-if="device" class="device ellipsis">
      <q-icon name="mdi-cast-connected" /> {{ device }}
    </span>
  </div>
</template>
<script setup>
import { computed } from 'vue'

const props = defineProps({
  track: { type: Object, default: null },
  title: { type: String, required: true },
  device: { type: String, default: '' },
  compact: Boolean,
})
const emit = defineEmits(['details'])
const titleId = computed(() => props.track?.bookGuid || props.track?.guid)
const credits = computed(() => {
  const track = props.track
  return [
    { kind: 'artist', guid: track?.artistGuid, name: track?.artist },
    { kind: 'album', guid: track?.albumGuid || track?.bookGuid, name: track?.albumTitle },
  ].filter((entry) => entry.name)
})
function open(id) {
  if (id) emit('details', id)
}
</script>
<style scoped>
.identity {
  display: grid;
  min-width: 0;
  gap: 5px;
  line-height: 1.24;
  text-align: left;
}
.track-title {
  color: #fff;
  font-size: clamp(23px, 3.55vw, 34px);
  font-weight: 750;
  letter-spacing: -0.03em;
  overflow-wrap: anywhere;
}
button {
  background: none;
  border: 0;
  padding: 0;
  font-family: inherit;
  line-height: inherit;
  text-align: left;
  cursor: pointer;
  max-width: 100%;
}
button:focus-visible {
  outline: 2px solid #78d5ff;
  outline-offset: 2px;
}
@media (hover: hover) {
  button:hover {
    text-decoration: underline;
  }
}
.credits {
  display: flex;
  gap: 6px;
  align-items: baseline;
  color: #c4cbd7;
  font-size: clamp(15px, 2.6vw, 18px);
  min-width: 0;
}
.credits button {
  color: inherit;
  font-size: inherit;
}
.credits .ellipsis {
  min-width: 0;
}
.device {
  color: #83d6ff;
  font-size: 11px;
}
.compact {
  gap: 2px;
}
.compact .track-title {
  font-size: 15px;
  letter-spacing: 0;
}
.compact .credits {
  gap: 4px;
  font-size: 13px;
}
@media (max-width: 699px) {
  .compact .track-title {
    font-size: 14px;
  }
  .compact .credits {
    font-size: 12px;
  }
}
@media (max-height: 480px) and (orientation: landscape) {
  .identity:not(.compact) .track-title {
    font-size: 20px;
  }
}
</style>
