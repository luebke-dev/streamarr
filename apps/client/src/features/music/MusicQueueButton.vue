<template>
  <q-btn
    flat
    round
    dense
    icon="mdi-playlist-play"
    :aria-label="$t('audioPlayer.addToQueue')"
    @click.stop
  >
    <q-tooltip>{{ $t('audioPlayer.addToQueue') }}</q-tooltip>
    <q-menu>
      <q-list dark>
        <q-item v-close-popup clickable @click="emit('queue', true)">
          <q-item-section avatar><q-icon name="mdi-playlist-play" /></q-item-section>
          <q-item-section>{{ $t('audioPlayer.playNext') }}</q-item-section>
        </q-item>
        <q-item v-close-popup clickable @click="emit('queue', false)">
          <q-item-section avatar><q-icon name="mdi-playlist-plus" /></q-item-section>
          <q-item-section>{{ $t('audioPlayer.addToQueue') }}</q-item-section>
        </q-item>
      </q-list>
    </q-menu>
  </q-btn>
</template>
<script setup>
const emit = defineEmits(['queue'])
</script>
