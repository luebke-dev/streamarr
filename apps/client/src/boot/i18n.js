import { defineBoot } from '#q-app/wrappers'
import { createI18n } from 'vue-i18n'
import { LocalStorage } from 'quasar'
import messages, { DEFAULT_LOCALE, loadLocale, resolveUiLocale } from 'src/i18n'

export default defineBoot(async ({ app }) => {
  const initial = resolveUiLocale(LocalStorage.getItem('user-language'))

  const i18n = createI18n({
    locale: initial,
    fallbackLocale: DEFAULT_LOCALE,
    globalInjection: true,
    messages,
  })

  if (initial !== DEFAULT_LOCALE && !messages[initial]) {
    const loaded = await loadLocale(initial)
    if (loaded) {
      i18n.global.setLocaleMessage(initial, loaded)
    } else {
      i18n.global.locale.value = DEFAULT_LOCALE
    }
  }

  app.use(i18n)
})
