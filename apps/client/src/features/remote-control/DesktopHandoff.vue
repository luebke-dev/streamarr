<template>
  <strong>{{ t('playPage.nativePlayback.transfer') }}</strong>
  <q-spinner v-if="busy" />
  <span v-else-if="failed">{{ t('playPage.nativePlayback.transferFailed') }}</span>
  <span v-else-if="!devices.length">{{ t('remoteControl.noDevices') }}</span>
  <q-btn
    v-for="device in devices"
    :key="device.device_id"
    flat
    no-caps
    icon="mdi-devices"
    :disable="busy"
    :label="device.name || device.browser || device.platform"
    @click="transfer(device)"
  />
</template>
<script setup>
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { otherOnlineDevices } from 'src/shared/devices/onlineDevices'
import { getMyDevices } from 'src/shared/devices/deviceApi'
import { sendPlayback } from 'src/features/remote-control/mediaHandoff'
const props = defineProps({ guid: String, position: Number, queue: Object })
const emit = defineEmits(['sent'])
const { t } = useI18n()
const auth = useAuthStore()
const remote = useRemoteControlStore()
const devices = ref([]),
  busy = ref(true),
  failed = ref(false)
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
onMounted(async () => {
  try {
    devices.value = otherOnlineDevices(await getMyDevices(), auth.deviceId)
  } catch {
    failed.value = true
  } finally {
    busy.value = false
  }
})
async function transfer(device) {
  busy.value = true
  const source = props.guid
  try {
    failed.value = !(await sendPlayback(
      remote,
      device,
      props.guid,
      props.position,
      controller.signal,
      props.queue,
    ))
    if (!failed.value && source === props.guid && !controller.signal.aborted) {
      remote.setTargetDevice(device)
      emit('sent')
    }
  } catch {
    failed.value = true
  } finally {
    busy.value = false
  }
}
</script>
