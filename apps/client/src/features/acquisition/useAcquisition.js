import { api } from 'src/shared/api/client'
import { useQuasar } from 'quasar'
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'

export const issueReasons = {
  wrong_content: 'player.reportWrongContent',
  wrong_language: 'player.reportWrongLanguage',
  bad_quality: 'player.reportBadQuality',
  bad_audio: 'player.reportBadAudio',
  broken_file: 'player.reportBrokenFile',
  subtitles: 'player.subtitles',
  other: 'player.reportOther',
}

export async function acquisitionRequest(path, { method = 'get', data, params, signal } = {}) {
  const result = await api.request({
    method,
    url: '/api/acquisition/' + path,
    data,
    params,
    signal,
  })
  return result.data
}

export function useAcquisition() {
  const { t } = useI18n()
  const $q = useQuasar()
  const pending = ref(0)
  const busy = computed(() => pending.value > 0)
  async function call(path, data, method = data ? 'post' : 'get') {
    pending.value++
    try {
      const result = await acquisitionRequest(path, { method, data })
      if (method !== 'get') $q.notify({ type: 'positive', message: t('acquisition.saved') })
      return result
    } catch (e) {
      const error = e.response?.data?.detail
      $q.notify({
        type: 'negative',
        message: typeof error === 'string' ? error : t('acquisition.checkPermissions'),
      })
    } finally {
      pending.value--
    }
  }
  return { busy, call, t }
}
