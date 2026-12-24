import { useI18n } from 'vue-i18n'
import { useClipboard } from 'src/shared/composables/useClipboard'
import { buildServerUrl } from 'src/platform/authStorage'

export function useInviteLink() {
  const { t } = useI18n()
  const { copy } = useClipboard()
  return (invite, success = 'invite.linkCopied') => {
    // The local WebView origin cannot serve a registration page.
    const { url } = buildServerUrl('/register')
    url.searchParams.set('invite', invite.token)
    return copy(url.href, { successMessage: t(success), errorMessage: t('invite.copyError') })
  }
}
