import { api } from 'boot/axios'
import { useQuasar } from 'quasar'
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

export function useAcquisition() {
  const { locale } = useI18n()
  const $q = useQuasar()
  const busy = ref(false)
  const tr = (de, en) => (locale.value.startsWith('de') ? de : en)
  async function call(path, data, method = data ? 'post' : 'get') {
    busy.value = true
    try {
      const result = await api.request({ method, url: '/api/acquisition/' + path, data })
      if (method !== 'get') $q.notify({ type: 'positive', message: tr('Gespeichert', 'Saved') })
      return result.data
    } catch (e) {
      const error = e.response?.data?.detail
      $q.notify({
        type: 'negative',
        message:
          typeof error === 'string'
            ? error
            : tr('Eingaben und Berechtigungen prüfen', 'Check values and permissions'),
      })
    } finally {
      busy.value = false
    }
  }
  return { busy, call, tr }
}
