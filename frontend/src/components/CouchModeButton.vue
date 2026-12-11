<template>
  <q-btn
    v-if="isSupported"
    flat
    dense
    round
    :icon="active ? 'mdi-sofa' : 'mdi-sofa-outline'"
    :color="active ? 'primary' : 'grey-7'"
    :aria-label="active ? $t('couch.exit') : $t('couch.enter')"
    :aria-pressed="active"
    @click="toggle"
  >
    <q-tooltip>
      {{ active ? $t('couch.exit') : $t('couch.enter') }}
    </q-tooltip>
  </q-btn>

  <!--
    Announced to a screen reader rather than only shown: couch mode is a change
    of *how* the interface reacts, which is invisible until a key is pressed.
  -->
  <span v-if="active" class="sr-only" role="status">{{ $t('couch.status') }}</span>

  <!--
    The controller is named when there is one and reported as missing when there
    is not. A user pressing a controller's buttons with no effect needs to know
    which of the two it is — the keyboard path works either way, and the hint
    says so.
  -->
  <span v-if="active" class="sr-only" role="status">
    {{ pads > 0 ? $t('couch.controllers', { count: pads }) : $t('couch.noController') }}
  </span>
</template>

<script setup>
import { useCouchMode } from 'src/composables/useCouchMode'

const { active, pads, isSupported, toggle } = useCouchMode()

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
