<template>
  <q-dialog ref="dialogRef" @hide="onDialogHide">
    <q-card dark style="width: 350px; max-width: 92vw">
      <q-card-section>
        <div class="text-h6">{{ $t('remoteControl.sendMessage') }}</div>
      </q-card-section>
      <q-card-section class="q-gutter-md">
        <p v-if="failed" class="text-negative" role="alert">
          {{ $t('remoteControl.commandFailed') }}
        </p>
        <q-input v-model="messageTitle" :label="$t('remoteControl.messageTitle')" dense outlined />
        <q-input
          v-model="messageText"
          :label="$t('remoteControl.messageText')"
          type="textarea"
          autogrow
          dense
          outlined
        />
      </q-card-section>
      <q-card-actions align="right">
        <q-btn flat :label="$t('common.cancel')" v-close-popup />
        <q-btn
          color="primary"
          :label="$t('remoteControl.sendMessageAction')"
          :disable="!messageText.trim()"
          :loading="messageSending"
          @click="sendMessage"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { ref, watch } from 'vue'
import { useDialogPluginComponent } from 'quasar'
import { targetKey } from 'src/shared/devices/onlineDevices'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'

defineEmits([...useDialogPluginComponent.emits])
const { dialogRef, onDialogHide, onDialogOK, onDialogCancel } = useDialogPluginComponent()
const remoteControlStore = useRemoteControlStore()
const target = targetKey(remoteControlStore.targetDevice)
const messageTitle = ref('')
const messageText = ref('')
const messageSending = ref(false)
const failed = ref(false)
watch(
  () => targetKey(remoteControlStore.targetDevice),
  () => onDialogCancel(),
)
async function sendMessage() {
  if (
    messageSending.value ||
    target !== targetKey(remoteControlStore.targetDevice) ||
    !messageText.value.trim()
  )
    return
  messageSending.value = true
  try {
    const sent = await remoteControlStore.sendMessageCommand({
      title: messageTitle.value.trim() || null,
      text: messageText.value.trim(),
    })
    if (sent) onDialogOK()
    else failed.value = true
  } finally {
    messageSending.value = false
  }
}
</script>
