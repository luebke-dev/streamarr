import { chord, isShoulder, repeatDelay, triggerLeadMs } from './touchActions'

// One clock per mounted controller. Each row owns a single deadline, so late
// timers never accumulate extra casts. Manual input bypasses this queue.
export function createActionQueue({ press, blocked, gcdSeconds }) {
  const jobs = new Map()
  const cooldowns = new WeakMap()
  const pauses = new WeakMap()
  let timer,
    current,
    lastMain = -Infinity
  function cancel(owner) {
    jobs.delete(owner)
    if (current?.job === owner) current.release?.(true)
    schedule()
  }
  function clear() {
    jobs.clear()
    clearTimeout(timer)
    current?.release?.(true)
  }
  function enqueue(owner, entries, { gapSeconds, once } = {}) {
    const start = performance.now()
    const spaced = Number.isFinite(gapSeconds) && gapSeconds >= 0.03 && gapSeconds <= 60
    const steps = entries.map((entry) => {
      const keys = chord(entry)
      const lead = isShoulder(keys[0]) && keys.some((k) => !isShoulder(k)) ? triggerLeadMs : 0
      return {
        entry,
        keys,
        lead,
        period: repeatDelay(entry),
        due: once ? start : Math.max(start, cooldowns.get(entry) ?? start),
      }
    })
    jobs.set(owner, { steps, once, spaced, pause: spaced ? Math.ceil(gapSeconds * 1000) : 30 })
    schedule()
    return () => cancel(owner)
  }
  function schedule() {
    clearTimeout(timer)
    if (current || !jobs.size) return
    if (blocked()) return clear()
    const now = performance.now()
    const seconds = gcdSeconds()
    const gcd = Number.isFinite(seconds)
      ? Math.max(0, Math.min(10_000, Math.ceil(seconds * 1000)))
      : 0
    let next = Infinity,
      chosen
    for (const [job, plan] of jobs) {
      for (const step of plan.steps) {
        const ready = Math.max(step.due, pauses.get(job.items) ?? 0, lastMain + gcd - step.lead)
        if (ready > now) {
          next = Math.min(next, ready)
          continue
        }
        // One GCD of preference per level, then age overdue rows so
        // short high-priority repeats cannot starve the rest.
        const level = [-1, 1].includes(step.entry.priority) ? step.entry.priority : 0
        const rank = step.due - level * Math.max(gcd, 250)
        if (!chosen || rank < chosen.rank) chosen = { job, plan, step, rank }
      }
    }
    if (!chosen) {
      if (Number.isFinite(next)) timer = setTimeout(schedule, Math.ceil(next - now))
      return
    }
    const { job, plan, step } = chosen
    const { once } = plan
    if (once && !once.valid()) {
      jobs.delete(job)
      once.expired()
      return schedule()
    }
    current = chosen
    chosen.release = press(
      step.keys,
      true,
      () => {
        current = null
        if (once) jobs.delete(job)
        else pauses.set(job.items, performance.now() + plan.pause)
        schedule()
      },
      () => {
        lastMain = performance.now()
        if (once) {
          once.sent()
          return
        }
        // Draw only at dispatch. A toggle or a wait in the queue must not reroll the cooldown.
        const min = repeatDelay({ repeatSeconds: step.entry.repeatMinSeconds })
        if (min && min < step.period)
          step.due = now + min + Math.floor(Math.random() * (step.period - min + 1))
        else if (plan.spaced || gcd) step.due = now + step.period
        else step.due += (1 + Math.floor((now - step.due) / step.period)) * step.period
        cooldowns.set(step.entry, step.due)
      },
    )
  }
  return { enqueue, cancel, clear }
}
