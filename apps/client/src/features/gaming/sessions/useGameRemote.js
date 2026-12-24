import { computed, reactive } from 'vue'
import { useDevicePlayback } from 'src/features/remote-control/useDevicePlayback'
import { createRemoteControl } from 'src/features/remote-control/remoteControl'

export function useGameRemote(toolbarVisible, changed) {
  const remote = reactive(createRemoteControl())
  const { online, volume, failed, supported, send } = useDevicePlayback(
    remote,
    changed,
    toolbarVisible,
  )
  const playing = computed(
    () => remote.targetNowPlaying?.is_playing ?? remote.targetDevice?.is_playing,
  )
  const toggle = computed(() => (playing.value ? 'pause' : 'resume'))
  function select(device) {
    if (!device) return remote.clearTargetDevice()
    remote.setTargetDevice(device)
    return remote.loadTargetSession()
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
