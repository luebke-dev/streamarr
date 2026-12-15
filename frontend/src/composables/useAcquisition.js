import { api } from 'boot/axios'
import { useQuasar } from 'quasar'
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'

export function useAcquisition() {
  const { t } = useI18n()
  const $q = useQuasar()
  const pending = ref(0)
  const busy = computed(() => pending.value > 0)
  async function call(path, data, method = data ? 'post' : 'get') {
    pending.value++
    try {
      const result = await api.request({ method, url: '/api/acquisition/' + path, data })
      if (method !== 'get') $q.notify({ type: 'positive', message: t('acquisition.saved') })
      return result.data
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
