import { inject, ref, shallowRef } from 'vue'
import { chord } from 'src/utils/touchActions'

export const auraSource = Symbol('auraSource')

// Empty/ambiguous frames break the streak. After a cast, require a positive
// sighting before another missing streak can trigger anything.
export function auraDecision() {
  let misses = 0
  let awaiting = false
  return (present) => {
    if (present !== false) misses = 0
    if (present === true) awaiting = false
    if (awaiting || present !== false || ++misses < 5) return false
    awaiting = true
    misses = 0
    return true
  }
}

export function useAuraWatch(blocked, enqueue) {
  const source = inject(auraSource, null)
  const active = shallowRef(null)
  const pending = shallowRef(null)
  const state = ref('')
  let timer
  function stop() {
    clearTimeout(timer)
    active.value?.cancel?.()
    pending.value = active.value = null
    state.value = ''
  }
  function select(id, entry, items) {
    stop()
    if (
      !source ||
      blocked() ||
      !source.scope() ||
      !Array.isArray(entry.aura) ||
      entry.aura.length !== 144
    )
      return
    const key =
      'streamarr.aura.v1.' +
      JSON.stringify([source.scope(), id, items.filter((i) => i.aura).map(chord)])
    const job = { id, entry, key }
    if (localStorage.getItem(key) === 'yes') start(job)
    else pending.value = job
  }
  function accept() {
    if (!pending.value || blocked()) return stop()
    localStorage.setItem(pending.value.key, 'yes')
    start(pending.value)
  }
  function start(job) {
    pending.value = null
    active.value = job
    state.value = 'checking'
    let missing = auraDecision()
    let lastValid = performance.now(),
      castAt = null
    async function check() {
      if (active.value !== job) return
      if (blocked()) return stop()
      const present = await source.check(job.entry.aura).catch(() => null)
      if (active.value !== job) return
      if (blocked()) return stop()
      const now = performance.now()
      if (now - lastValid > 4000 || (castAt != null && now - castAt > 4000)) {
        job.cancel?.()
        state.value = 'paused'
        return
      }
      if (typeof present === 'boolean') lastValid = now
      if (present === true) castAt = null
      state.value = present === true ? 'present' : present === false ? 'missing' : 'checking'
      if (present !== false && job.cancel && castAt == null) {
        job.cancel()
        job.cancel = null
        missing = auraDecision()
      }
      if (missing(present)) {
        job.cancel = enqueue(job, {
          valid: () =>
            active.value === job &&
            state.value === 'missing' &&
            performance.now() - lastValid < 500,
          expired: () => {
            job.cancel = null
            missing = auraDecision()
          },
          sent: () => {
            castAt = performance.now()
          },
        })
      }
      timer = setTimeout(check, 200)
    }
    void check()
  }
  return { active, pending, select, stop, state, accept }
}
