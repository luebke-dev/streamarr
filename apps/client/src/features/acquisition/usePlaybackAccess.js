import { computed, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { acquisitionRequest } from './useAcquisition'
import { selectApproval } from 'src/features/playback/approval'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'

const icons = {
  locked: 'mdi-lock-outline',
  pending: 'mdi-clock-outline',
  starting: 'mdi-progress-clock',
  active: 'mdi-play-circle-outline',
  approved: 'mdi-play',
}
export function accessAction(access, t) {
  if (!access) return null
  const { state, reason, request_guid: request } = access
  if (state === 'locked' && reason === 'platform') {
    return { icon: icons.locked, label: t('access.platformLocked'), disabled: true }
  }
  if (state === 'request') {
    const timed = reason === 'outside_hours' || reason === 'budget_exhausted'
    return {
      icon: timed ? 'mdi-clock-plus-outline' : 'mdi-lock-outline',
      label: t('access.' + (timed ? reason : 'request')),
      disabled: false,
    }
  }
  return {
    icon: icons[state] || icons.locked,
    label: t('access.' + (Object.hasOwn(icons, state) ? state : 'locked')),
    disabled: state !== 'approved' || !request,
  }
}

export function askForTime(library, reason) {
  return acquisitionRequest('time/' + library + '/' + reason, { method: 'post' })
}

export function usePlaybackAccess({ item, availability, refresh, resumingGame }) {
  const { t } = useI18n()
  const q = useQuasar()
  const busy = ref(false)
  const target = computed(() => availability.value?.target_guid || item.value?.guid)
  const access = computed(() => {
    const current = availability.value?.access
    if (resumingGame.value && current?.state === 'active') return null
    if (current) return current
    if (availability.value || !item.value?.playback_denial) return null
    return { state: 'locked', reason: item.value.playback_denial }
  })
  const action = computed(() => accessAction(access.value, t))
  // While a parent reviews an exception, update the normal button in place.
  usePageRefresh(refresh, 5000, {
    enabled: () =>
      !!refresh &&
      !busy.value &&
      !!access.value &&
      ['pending', 'starting', 'approved', 'active'].includes(access.value.state),
  })
  usePageRefresh(refresh, 30000, {
    enabled: () => !!refresh && !busy.value && ['request', 'locked'].includes(access.value?.state),
  })
  async function activate(play) {
    const current = access.value
    if (!current) return play()
    if (busy.value || action.value.disabled || !target.value) return
    const id = target.value
    if (current.state === 'approved') {
      selectApproval(id, current.request_guid)
      return play()
    }
    busy.value = true
    try {
      if (current.library) await askForTime(current.library, current.reason)
      else await acquisitionRequest('item/' + id + '/access', { method: 'post' })
      if (id !== target.value) return
      availability.value = {
        ...availability.value,
        access: { ...current, state: 'pending' },
      }
      q.notify({ type: 'positive', message: t('access.sent') })
    } catch (error) {
      if (id === target.value) {
        q.notify({
          type: 'warning',
          message: t(
            error.response?.status === 429 ? 'acquisition.watchLimit' : 'common.actionFailed',
          ),
        })
        await refresh?.()
      }
    } finally {
      busy.value = false
    }
  }
  return { action, busy, activate }
}
