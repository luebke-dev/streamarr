import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { settingsDateFormatter } from 'src/shared/composables/useMediaFormatters'
import { getDisplayName } from 'src/shared/utils/userDisplay'

export function useInvitationRows(data) {
  const { t, locale } = useI18n()
  const formatDate = settingsDateFormatter({ locale, t })
  const shortDate = computed(
    () => new Intl.DateTimeFormat(locale.value, { dateStyle: 'short', timeStyle: 'short' }),
  )
  function statusOf(invite) {
    if (invite.is_used || invite.current_uses >= invite.max_uses) return 'accepted'
    if (!invite.is_active) return 'inactive'
    if (Date.parse(invite.expires_at) <= Date.now()) return 'expired'
    return 'pending'
  }

  function dateMetric(key, value) {
    return {
      key,
      label: t('invite.' + key),
      value: shortDate.value.format(new Date(value)),
      hint: formatDate(value),
    }
  }

  function describe(invite) {
    const state = statusOf(invite)
    const status = t('invite.status.' + state)
    const recipient = invite.used_by ? getDisplayName(invite.used_by) : ''
    const label = invite.description || t('invite.link')
    const reference = label + ' · ' + formatDate(invite.created_at)
    return {
      invite,
      guid: invite.guid,
      label,
      reference,
      status,
      recipient,
      creator: invite.created_by ? getDisplayName(invite.created_by) : t('adminInvites.system'),
      available: state === 'pending',
      color: {
        accepted: 'text-positive',
        pending: 'text-blue-3',
        expired: 'text-red-4',
        inactive: 'text-grey-5',
      }[state],
      searchTerms: [status, recipient, reference, formatDate(invite.expires_at)].join(' '),
      created_at: Date.parse(invite.created_at),
      expires_at: Date.parse(invite.expires_at),
      metrics: [
        dateMetric('createdAt', invite.created_at),
        dateMetric('expiresAt', invite.expires_at),
        {
          key: 'uses',
          label: t('invite.uses'),
          value: invite.current_uses + ' / ' + invite.max_uses,
        },
      ],
    }
  }

  return computed(() => data.value.map(describe))
}
