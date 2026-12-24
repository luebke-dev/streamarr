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
import { useRemoteControlStore } from 'stores/remoteControl'
import { getMyDevices } from 'src/services/mediaComponentsService'
import { sendPlayback } from 'src/services/mediaHandoff'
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
    devices.value = (await getMyDevices({ page_size: 100 })).items.filter(
      (d) => d.device_id && d.device_id !== auth.deviceId && d.is_ws_connected,
    )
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
