import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { getActiveGroups } from 'src/shared/api/groups'
import { getPackages } from 'src/shared/api/subscriptions'
import { useAuthStore } from 'src/shared/session/auth'
import { getSubscription, getPaymentMethods, subscribe, cancelActive } from './membershipUserService'
import { logger } from 'src/shared/utils/logger'

export function usePlanManagement() {
  const { t } = useI18n()
  const $q = useQuasar()
  const auth = useAuthStore()

  // --- Helpers ---------------------------------------------------------
  const getCardIcon = (type) => (type === 'paypal' ? 'account_balance_wallet' : 'credit_card')

  /**
   * Build a localized feature bullet list from a Group's permission flags.
   * The mapping intentionally hides defaults (e.g. ``true`` for ``allow_play``)
   * to keep the card concise.
   */
  function getFeaturesFromGroup(group) {
    if (!group) return []
    const out = []
    const libs = Array.isArray(group.allowed_libraries) ? group.allowed_libraries.length : 0
    if (libs > 0) {
      out.push(t('membership.featureLibraries', { count: libs }))
    }
    if (group.max_concurrent_streams > 0) {
      out.push(
        t('membership.featureScreens', { count: group.max_concurrent_streams }),
      )
    }
    if (group.max_video_quality) {
      out.push(
        t('membership.featureVideoQuality', {
          quality: group.max_video_quality.toUpperCase(),
        }),
      )
    }
    if (group.max_audio_quality) {
      out.push(
        t(`membership.featureAudio_${group.max_audio_quality}`),
      )
    }
    if (group.allow_downloads) {
      out.push(t('membership.featureDownloads'))
    }
    return out
  }

  function formatPrice(priceCents, currency) {
    const amount = (priceCents || 0) / 100
    return `${amount.toFixed(2)} ${(currency || 'EUR').toUpperCase()}`
  }

  function mapPaymentMethod(method) {
    if (!method?.card) return null
    return {
      type: method.card.brand,
      lastFour: method.card.last4,
      expiry: `${String(method.card.exp_month).padStart(2, '0')}/${String(method.card.exp_year).slice(-2)}`,
    }
  }

  // --- Reactive state --------------------------------------------------
  const showPaymentDialog = ref(false)
  const showPlanDialog = ref(false)
  const showCancelDialog = ref(false)
  const selectedPlan = ref(null)
  const renewing = ref(false)
  const changingPlan = ref(false)
  const updatingPayment = ref(false)
  const cancelling = ref(false)
  const loading = ref(false)

  /** Active subscription's package, ``null`` when the user has no plan. */
  const currentPlan = ref(null)

  /** All purchasable packages, hydrated from the backend. */
  const availablePlans = ref([])

  /** Default Stripe payment method, ``null`` when none is on file. */
  const paymentMethod = ref(null)

  // --- API actions -----------------------------------------------------
  function notifyError(messageKey, err) {
    logger.error(`[membership] ${messageKey}:`, err)
    $q.notify({ type: 'negative', message: t(messageKey) })
  }

  async function fetchGroups() {
    // Only admins may read group permissions. Packages work without the feature list.
    if (!auth.isSuperuser) return new Map()
    try {
      const groups = await getActiveGroups()
      return new Map(groups.map((group) => [group.guid, group]))
    } catch (error) {
      logger.warn('Failed to fetch groups for membership features:', error)
      return new Map()
    }
  }

  function buildPlan(pkg, group) {
    return {
      id: pkg.guid,
      name: pkg.name,
      description: pkg.description || '',
      price: formatPrice(pkg.price_cents, pkg.currency),
      priceCents: pkg.price_cents,
      features: getFeaturesFromGroup(group),
    }
  }

  async function refresh() {
    loading.value = true
    try {
      const [packages, sub, methods, groupsById] = await Promise.all([
        getPackages({ active_only: true }),
        getSubscription(),
        getPaymentMethods(),
        fetchGroups(),
      ])
      availablePlans.value = packages.map((p) => buildPlan(p, groupsById.get(p.group_id)))

      if (sub) {
        const pkg = packages.find((p) => p.guid === sub.package_id)
        currentPlan.value = pkg
          ? {
              ...buildPlan(pkg, groupsById.get(pkg.group_id)),
              status: sub.status === 'cancelled' ? 'expiring' : sub.status,
              nextBilling: sub.expires_at ? new Date(sub.expires_at) : null,
            }
          : null
      } else {
        currentPlan.value = null
      }

      const defaultMethod = methods.find((m) => m.is_default) || methods[0] || null
      paymentMethod.value = mapPaymentMethod(defaultMethod)
    } catch (err) {
      notifyError('membership.loadingError', err)
    } finally {
      loading.value = false
    }
  }

  async function renewCurrentPlan() {
    if (!currentPlan.value?.id) return
    try {
      renewing.value = true
      await subscribe(currentPlan.value.id)
      await refresh()
    } catch (err) {
      notifyError('membership.renewalError', err)
    } finally {
      renewing.value = false
    }
  }

  function selectPlan(plan) {
    selectedPlan.value = plan
    showPlanDialog.value = true
  }

  async function confirmPlanChange() {
    if (!selectedPlan.value?.id) return
    try {
      changingPlan.value = true
      // Plan change = cancel existing + subscribe to new. There is no atomic
      // change-plan endpoint, and the backend rejects a second /subscribe
      // while a subscription is still active (400), so the cancel must come
      // first. That makes this a non-atomic, two-step mutation.
      if (currentPlan.value) await cancelActive()
      await subscribe(selectedPlan.value.id)
      await refresh()
      showPlanDialog.value = false
      selectedPlan.value = null
    } catch (err) {
      notifyError('membership.planChangeError', err)
      // A partial failure (cancel succeeded, subscribe failed) may have left
      // the user with no active subscription. Re-sync from the backend so the
      // UI reflects the true state instead of the stale old plan.
      await refresh()
    } finally {
      changingPlan.value = false
    }
  }

  async function updatePaymentMethod(payload) {
    // Stripe Card Element confirmed the SetupIntent in the dialog and emitted
    // ``{ paymentMethodId }``. We re-fetch the saved payment methods so the
    // UI shows the freshly-attached card.
    try {
      updatingPayment.value = true
      if (payload?.paymentMethodId) {
        const methods = await getPaymentMethods()
        const fresh =
          methods.find((m) => m.id === payload.paymentMethodId) ||
          methods.find((m) => m.is_default) ||
          methods[0]
        const mapped = mapPaymentMethod(fresh)
        if (mapped) paymentMethod.value = mapped
      }
      showPaymentDialog.value = false
    } catch (err) {
      notifyError('membership.paymentUpdateError', err)
    } finally {
      updatingPayment.value = false
    }
  }

  async function confirmCancelSubscription() {
    try {
      cancelling.value = true
      await cancelActive()
      await refresh()
      showCancelDialog.value = false
    } catch (err) {
      notifyError('membership.cancellationError', err)
    } finally {
      cancelling.value = false
    }
  }

  return {
    // state
    currentPlan,
    availablePlans,
    paymentMethod,
    selectedPlan,
    showPaymentDialog,
    showPlanDialog,
    showCancelDialog,
    loading,
    renewing,
    changingPlan,
    updatingPayment,
    cancelling,
    // helpers
    getCardIcon,
    // actions
    refresh,
    renewCurrentPlan,
    selectPlan,
    confirmPlanChange,
    updatePaymentMethod,
    confirmCancelSubscription,
  }
}
