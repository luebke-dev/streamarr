import { computed, reactive, ref, watch } from 'vue'
import { useDevicePlayback } from './useDevicePlayback'
import { createRemoteControl } from 'src/stores/remoteControl'

export function useGameRemote(toolbarVisible, changed) {
  const remote = reactive(createRemoteControl())
  const { lastEvent, volume, reset } = useDevicePlayback(remote, changed)
  const failed = ref(false)
  const playing = computed(
    () => remote.targetNowPlaying?.is_playing ?? remote.targetDevice?.is_playing,
  )
  const toggle = computed(() => (playing.value ? 'pause' : 'resume'))
  const online = computed(() => !!remote.targetSession && remote.targetDevice?.is_ws_connected)
  function select(device) {
    reset()
    failed.value = false
    if (!device) return remote.clearTargetDevice()
    remote.setTargetDevice(device)
    return remote.loadTargetSession()
  }

  watch([toolbarVisible, () => remote.targetDevice?.device_id], ([visible, id], _, cleanup) => {
    if (!visible || !id) return
    const refresh = () => {
      if (!remote.targetSessionLoading && !document.hidden && Date.now() - lastEvent.value > 5000)
        remote.loadTargetSession()
    }
    refresh()
    const timer = setInterval(refresh, 3000)
    cleanup(() => clearInterval(timer))
  })

  function supported(command) {
    return online.value && remote.isCommandSupported(command)
  }
  async function send(command, payload) {
    const id = remote.targetDevice?.device_id
    const ok =
      supported(command) &&
      (await (command === 'play_command'
        ? remote.sendPlayCommand([payload.guid], { startPositionSeconds: payload.position })
        : remote.sendRemoteCommand(command, payload)))
    if (id === remote.targetDevice?.device_id) failed.value = !ok
    return ok && id === remote.targetDevice?.device_id
  }
  function action(name) {
    if (name === 'close') return select(null)
    if (name === 'pause') return send(toggle.value)
    if (name === 'rewind' || name === 'forward')
      return send(name === 'rewind' ? 'skip_backward' : 'skip_forward', { seconds: 10 })
    if (['previous', 'next', 'mute', 'stop'].includes(name)) return send(name)
  }
  return { remote, volume, select, action, send, supported, failed, toggle, online }
}
