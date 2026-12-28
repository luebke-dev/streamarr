import { computed, ref, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { buildOptions, message, readBuild, runAction, setAutomatic } from './installationService'

const stable = new Set([
  'waiting',
  'prepared',
  'draft',
  'tested',
  'review',
  'published',
  'superseded',
  'failed',
  'cancelled',
  'removed',
  'cleanup_failed',
])

export function useInstallation(id, changed) {
  const { t } = useI18n()
  const $q = useQuasar()
  const job = ref(null)
  const options = ref(null)
  const offline = ref(false)
  const pending = ref(false)
  const problem = ref('')
  const viewing = ref(false)
  let generation = 0
  let closed = false
  let nextPoll = 0
  const connectable = computed(
    () =>
      !!job.value?.owns_session &&
      job.value.session &&
      ['manual', 'testing'].includes(job.value.phase) &&
      !job.value.plan.automatic,
  )
  async function read() {
    const current = ++generation
    try {
      const [result, resources] = await Promise.all([
        readBuild(id),
        options.value || buildOptions(),
      ])
      if (closed || current !== generation) return
      if (job.value && (job.value.attempt !== result.attempt || job.value.phase !== result.phase)) {
        if (['published', 'superseded', 'removed', 'cancelled'].includes(result.phase)) changed()
        viewing.value = false
        problem.value = ''
      }
      options.value = resources
      job.value = result
      if (!connectable.value) viewing.value = false
      offline.value = false
      nextPoll = Date.now() + (stable.has(result.phase) && !result.plan.automatic ? 18000 : 2600)
    } catch {
      if (!closed && current === generation) offline.value = true
    }
  }
  usePageRefresh(read, 3000, {
    immediate: true,
    enabled: () => !pending.value && (offline.value || Date.now() >= nextPoll),
  })
  onBeforeUnmount(() => {
    closed = true
  })
  async function apply(target, action, body) {
    if (closed) return
    problem.value = ''
    viewing.value = false
    try {
      if (action === 'autoOn' || action === 'autoOff')
        await setAutomatic(target, action === 'autoOn')
      else await runAction(target, action, body)
      if (closed) return
      if (['publish', 'uninstall', 'sharing', 'rollback'].includes(action)) changed()
      await read()
      if (
        !offline.value &&
        connectable.value &&
        ['start', 'takeover', 'test', 'reject_step'].includes(action)
      )
        viewing.value = true
    } catch (e) {
      await read()
      problem.value = message(t, e.response?.data?.detail)
    } finally {
      pending.value = false
    }
  }
  function request(action, changes = {}) {
    if (pending.value || !job.value || offline.value || closed) return
    const target = job.value
    const body = JSON.parse(JSON.stringify(changes))
    generation++
    pending.value = true
    if (['refresh', 'stage', 'retry', 'retry_cleanup', 'reject_step'].includes(action)) {
      return apply(target, action, body)
    }
    const title = t('installations.action.' + action)
    $q.dialog({
      title,
      message: t('installations.confirm.' + action),
      ok: {
        label: title,
        noCaps: true,
        color: ['cancel', 'uninstall'].includes(action) ? 'negative' : 'primary',
      },
      cancel: { label: t('common.cancel'), flat: true, noCaps: true },
    })
      .onOk(() => apply(target, action, body))
      .onCancel(() => {
        pending.value = false
      })
  }
  return {
    job,
    options,
    error: computed(() => (offline.value ? t('installations.unavailable') : problem.value)),
    busy: computed(() => offline.value || pending.value),
    viewing,
    connectable,
    request,
  }
}
