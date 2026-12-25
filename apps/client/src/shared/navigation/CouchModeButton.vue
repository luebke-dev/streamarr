<template>
  <q-btn
    v-if="isSupported"
    flat
    dense
    round
    :icon="active ? 'mdi-sofa' : 'mdi-sofa-outline'"
    :aria-label="active ? $t('couch.exit') : $t('couch.enter')"
    :aria-pressed="active"
    @click="toggle"
  >
    <q-tooltip>
      {{ active ? $t('couch.exit') : $t('couch.enter') }}
    </q-tooltip>
  </q-btn>

  <span v-if="active" class="sr-only" role="status">{{ $t('couch.status') }}</span>
</template>

<script setup>
import { useCouchMode } from 'src/shared/navigation/useCouchMode'

const { active, isSupported, toggle } = useCouchMode()
</script>

<style scoped>
/* Visible to assistive technology only. Not `display: none`, which would remove
   it from the accessibility tree as well. */
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
</style>
