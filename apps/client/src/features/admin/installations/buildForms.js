export const stores = { steam: 'Steam', gog: 'GOG', epic: 'Epic Games', amazon: 'Amazon Games' }
const GiB = 1024 ** 3

export function destination(job) {
  return job.plan.runner === 'wine' ? 'S:\\' : '/streamarr/builds/' + job.attempt
}

export function phaseIcon(phase) {
  if (['published', 'superseded'].includes(phase)) return 'mdi-package-variant-closed-check'
  if (['failed', 'cleanup_failed'].includes(phase)) return 'mdi-alert-circle-outline'
  if (['removed', 'cancelled'].includes(phase)) return 'mdi-archive-outline'
  if (['installing', 'manual', 'testing'].includes(phase)) return 'mdi-monitor-play'
  if (['step_review', 'input_review', 'review'].includes(phase)) return 'mdi-shield-check-outline'
  return 'mdi-package-variant'
}

export function program() {
  return { executable: '', working: '', arguments: [] }
}

export function programs(files, runner) {
  const kind = runner === 'wine' ? 'windows' : 'linux'
  return files.programs.filter((row) => row.kind === kind).map((p) => p.path)
}

// A suggested path is always reviewed before it can run.
export function suggest(files, runner, setup = false) {
  const all = programs(files, runner)
  const isSetup = (p) => /(^|\/)(setup|install|launcher|unins|redist|vcredist|dxsetup)/i.test(p)
  const best = all.filter((p) => isSetup(p) === setup)
  return best.length === 1 ? best[0] : ''
}

export function newPlan(job, options) {
  const runner =
    (options.runners.find((r) => programs(job.package, r.id).length) || options.runners[0])?.id ||
    ''
  return {
    runner,
    host: options.hosts.find((h) => h.id === job.host)?.id || options.hosts[0]?.id || '',
    edition: job.edition,
    method: 'portable',
    components: [],
    required: [],
    main: program(),
    before: [],
    space: 8,
    trusted: false,
    verified_list: false,
    agent: false,
  }
}

export function stageRequest(form) {
  const { space, method, main, before, agent, ...rest } = form
  const working_bytes = Math.ceil(Number(space) * GiB)
  return {
    plan: {
      ...rest,
      working_bytes,
      method,
      ...(method === 'installer' ? { main, before, agent } : {}),
    },
  }
}

export function newDraft(job) {
  if (job.draft) return JSON.parse(JSON.stringify(job.draft))
  return {
    ...program(),
    executable: suggest(job.output, job.plan.runner),
    workspace: true,
    mods: [],
    saves: [],
    options: {},
    initialize: [],
  }
}

export function testRequest(form) {
  return { draft: { ...form, ...(form.workspace ? {} : { mods: [], saves: [] }) } }
}

export function newSharing(job) {
  const current = job.plan.sharing
  return {
    seats: current?.seats ?? (stores[job.source] ? 1 : 0),
    players: [...(current?.players || [])],
    requires_separate_installation: current?.requires_separate_installation || false,
  }
}

export function compatibleSharing(job, sharing) {
  if (!Number.isInteger(sharing.seats) || sharing.seats < 0 || sharing.seats > 64) return false
  if (sharing.requires_separate_installation) return job.phase === 'published'
  return !stores[job.source] || (sharing.seats > 0 && sharing.players.length > 0)
}
