import { AVAILABLE_LOCALES } from 'src/i18n'

export const MEDIA_LANGUAGES = [
  { value: 'en', label: 'English', flag: '🇺🇸' },
  { value: 'de', label: 'Deutsch', flag: '🇩🇪' },
  { value: 'fr', label: 'Français', flag: '🇫🇷' },
  { value: 'es', label: 'Español', flag: '🇪🇸' },
  { value: 'it', label: 'Italiano', flag: '🇮🇹' },
  { value: 'pt', label: 'Português', flag: '🇧🇷' },
  { value: 'ja', label: '日本語', flag: '🇯🇵' },
  { value: 'ko', label: '한국어', flag: '🇰🇷' },
  { value: 'zh', label: '中文', flag: '🇨🇳' },
  { value: 'ru', label: 'Русский', flag: '🇷🇺' },
  { value: 'hi', label: 'हिन्दी', flag: '🇮🇳' },
  { value: 'ar', label: 'العربية', flag: '🇸🇦' },
]

export const UI_LANGUAGES = AVAILABLE_LOCALES.map((value) => {
  const language = value.split('-')[0]
  const option = MEDIA_LANGUAGES.find((item) => item.value === language)
  return { value, label: option?.label ?? value, flag: option?.flag }
})

export const SUBTITLE_LANGUAGES_OFF = { value: null, label: 'Off', flag: '🚫' }
export const LIBRARY_LANGUAGES = [...MEDIA_LANGUAGES, { value: 'nl', label: 'Nederlands' }]

export const SUBTITLE_LANGUAGES = MEDIA_LANGUAGES

export function languageLabel(option) {
  if (typeof option === 'string') return option
  return option ? [option.flag, option.label].filter(Boolean).join(' ') : ''
}

export function getMediaLanguageLabel(code) {
  const lang = MEDIA_LANGUAGES.find((l) => l.value === code)
  return languageLabel(lang ?? code)
}
