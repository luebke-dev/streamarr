<template>
  <q-dialog ref="dialogRef" @hide="onDialogHide">
    <q-card class="q-dialog-plugin bg-dark text-white">
      <q-card-section>
        <div class="text-h6">{{ $t('audioPlayer.chooseDevice') }}</div>
        <div v-if="title" class="text-grey-4 q-mt-sm">
          {{ $t('audioPlayer.currentOnDevice', { device, title }) }}
        </div>
        <div v-else class="text-grey-4 q-mt-sm">
          {{ $t('remoteControl.remotePlayError', { device }) }}
        </div>
      </q-card-section>
      <q-list>
        <q-item clickable autofocus @click="onDialogOK('local')">
          <q-item-section avatar><q-icon name="mdi-headphones" /></q-item-section>
          <q-item-section>{{ $t('remoteControl.localPlayback') }}</q-item-section>
        </q-item>
        <q-item v-if="canReplace" clickable @click="onDialogOK('remote')">
          <q-item-section avatar><q-icon name="mdi-monitor-speaker" /></q-item-section>
          <q-item-section>
            <q-item-label>{{ $t('audioPlayer.listenOn', { device }) }}</q-item-label>
            <q-item-label caption>{{ $t('audioPlayer.replaceVideo') }}</q-item-label>
          </q-item-section>
        </q-item>
      </q-list>
      <q-card-actions align="right">
        <q-btn flat no-caps :label="$t('common.cancel')" @click="onDialogCancel" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { useDialogPluginComponent } from 'quasar'

defineProps({ device: String, title: String, canReplace: Boolean })
defineEmits([...useDialogPluginComponent.emits])
const { dialogRef, onDialogHide, onDialogOK, onDialogCancel } = useDialogPluginComponent()
</script>
