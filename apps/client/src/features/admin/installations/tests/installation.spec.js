import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { QCheckbox, QBtn, QSelect } from 'quasar'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'
import GameInstallationStatus from 'src/features/gaming/sessions/GameInstallationStatus.vue'
import InstallationQueue from '../InstallationQueue.vue'
import InstallationDialog from '../InstallationDialog.vue'
import ReviewAction from '../ReviewAction.vue'
import {
  compatibleSharing,
  programs,
  runnerName,
  newSharing,
  newPlan,
  stageRequest,
  newDraft,
  testRequest,
} from '../buildForms'
import { sessionTicket } from '../installationService'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

const base = '/api/coordinator/installations'
const options = {
  runners: [
    { id: 'linux', image: 'local/linux:version', hosts: ['host'] },
    { id: 'wine', image: 'local/wine:version', hosts: ['host'] },
  ],
  hosts: [{ id: 'host', name: 'Test' }],
  players: [{ id: 'one', name: 'Kim' }],
  agent: true,
  suggestions: true,
  automatic: true,
}
const volume = {
  programs: [
    { path: 'setup.exe', kind: 'windows' },
    { path: 'bin/play.exe', kind: 'windows' },
  ],
  count: 2,
  missing: [],
  components: [],
  bytes: 2500,
}
function fixture(phase = 'waiting') {
  return {
    id: 'build',
    attempt: 'first',
    version: 7,
    game_title: 'Fixture',
    source: 'download',
    release: '1.0',
    edition: 'Test',
    plan:
      phase === 'waiting'
        ? {}
        : { runner: 'wine', method: 'installer', image: 'local/wine:version' },
    phase,
    destination: phase === 'waiting' ? null : 'S:\\',
    package: volume,
    output: volume,
    free: 999999999,
    seats: 0,
    checks: phase === 'review' ? 2 : 0,
  }
}
let page
let job
let dialog
const click = (s) =>
  page
    .findAll('button')
    .find((b) => b.text().includes(s))
    .trigger('click')
async function open(component = InstallationDialog, props = { id: 'build' }) {
  page = mount(component, {
    props,
    attachTo: document.body,
    global: { plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })] },
  })
  page.vm.$q.notify = vi.fn()
  page.vm.$q.dialog = vi.fn(() => ({
    onOk(fn) {
      dialog = fn
      return this
    },
    onCancel() {
      return this
    },
  }))
  await flushPromises()
}
beforeEach(() => {
  vi.resetAllMocks()
  job = fixture()
  dialog = null
  api.get.mockImplementation(async (url) => ({
    data: url.endsWith('/options') ? options : url === base ? { items: [job], more: false } : job,
  }))
  api.post.mockResolvedValue({ data: {} })
})
afterEach(() => {
  page?.unmount()
  vi.restoreAllMocks()
})

it('opens an archive only after confirmation and retains the exact attempt', async () => {
  job.archives = ['game.7z.001']
  job.package = { ...volume, programs: [] }
  await open()
  expect(page.text()).toContain('game.7z.001')
  expect(page.findAllComponents(QCheckbox)).toHaveLength(0)
  expect(page.find('button[type=submit]').exists()).toBe(false)
  await click('Dateien entpacken')
  expect(api.post).not.toHaveBeenCalled()
  await dialog()
  await flushPromises()
  expect(api.post).toHaveBeenCalledWith(
    base + '/build/actions',
    { attempt: 'first', version: 7, action: 'unpack', archive: 'game.7z.001', confirmed: true },
    expect.anything(),
  )
})
it('requires a choice for multiple archives and never installs a file implicitly', async () => {
  job.archives = ['A.iso', 'B.zip']
  job.package = { ...volume, programs: [] }
  await open()
  const button = page.findAll('button').find((b) => b.text().includes('Dateien entpacken'))
  expect(button.element.disabled).toBe(true)
  expect(api.post).not.toHaveBeenCalled()
})
it('only reads admin jobs for the current queue or title', async () => {
  await open(InstallationQueue, {})
  expect(api.get).toHaveBeenLastCalledWith(base, {
    params: expect.objectContaining({ active: true }),
  })
  expect(page.text()).toContain('Fixture')
  page.unmount()
  await open(InstallationQueue, { game: 'item' })
  expect(api.get).toHaveBeenLastCalledWith(base, {
    params: expect.objectContaining({ active: false, game: 'item' }),
  })
  expect(page.text()).toContain('Paket hinzufügen')
  expect(api.post).not.toHaveBeenCalled()
})
it('uses only player availability and no admin routes on game pages', async () => {
  await open(GameInstallationStatus, { guid: 'item', summary: { state: 'waiting' } })
  expect(page.text()).toContain('Installation ausstehend')
  expect(page.find('button').exists()).toBe(false)
  await page.setProps({ summary: { state: 'shared', restriction: 'no_build_seat' } })
  expect(page.text()).toContain('Alle Kopien sind belegt')
  await page.setProps({ summary: { state: 'shared', edition: 'Deluxe', mods: true } })
  expect(page.text()).toContain('Deluxe')
  expect(api.get).not.toHaveBeenCalled()
  await page.get('button').trigger('click')
  expect(api.post).not.toHaveBeenCalled()
  await dialog()
  expect(api.post).toHaveBeenCalledWith(base + '/games/item/reset-mods')
})
it('suggests the single compatible game file, never silently reuses installer arguments for portable folders', () => {
  const form = newPlan(job, options)
  expect(form.runner).toBe('wine')
  form.agent = true
  form.before = [{ executable: 'other.exe' }]
  const { plan } = stageRequest(form)
  expect(plan).not.toHaveProperty('agent')
  expect(plan).not.toHaveProperty('before')
  expect(plan).not.toHaveProperty('main')
  const draft = newDraft(fixture('draft'))
  expect(draft.executable).toBe('bin/play.exe')
  expect(draft.writable).toEqual([])
  draft.writable = ['Data/Players', 'camera.xml']
  expect(testRequest(draft).draft.writable).toEqual(draft.writable)
  const earlier = { executable: 'old.exe', workspace: true }
  expect(newDraft({ draft: earlier }).writable).toEqual([])
  draft.workspace = false
  draft.mods = ['private']
  expect(testRequest(draft).draft).toMatchObject({ mods: [], saves: [], writable: [] })
  expect(draft.writable).toHaveLength(2)
})
it('resets consent when the selection changes and stages only after review', async () => {
  await open()
  const checks = page.findAllComponents(QCheckbox)
  const stage = () => page.findAllComponents(QBtn).find((b) => b.text().includes('vorbereiten'))
  expect(stage().props('disable')).toBe(true)
  for (const box of checks) await box.trigger('click')
  await flushPromises()
  expect(stage().props('disable')).toBe(false)
  page.getComponent(QSelect).vm.$emit('update:modelValue', 'installer')
  await flushPromises()
  expect(stage().props('disable')).toBe(true)
  expect(page.text()).toContain(de.installations.useAgent)
  expect(api.post).not.toHaveBeenCalled()
})
it('accepts a suggested installer only after review and resets trust without starting', async () => {
  await open()
  for (const box of page.findAllComponents(QCheckbox)) await box.trigger('click')
  api.post.mockResolvedValue({
    data: {
      runner: 'wine',
      role: 'installer',
      program: { executable: 'setup.exe', working: '', arguments: [] },
    },
  })
  expect(api.post).not.toHaveBeenCalled()
  await click(de.installations.suggestion)
  await flushPromises()
  expect(api.post).toHaveBeenCalledExactlyOnceWith(
    base + '/build/suggest',
    { attempt: 'first', version: 7 },
    expect.objectContaining({ signal: expect.anything() }),
  )
  expect(page.getComponent(QSelect).props('modelValue')).toBe('portable')
  await click(de.installations.applySuggestion)
  await flushPromises()
  expect(page.getComponent(QSelect).props('modelValue')).toBe('installer')
  expect(page.findAllComponents(QCheckbox).every((c) => !c.props('modelValue'))).toBe(true)
  expect(api.post).toHaveBeenCalledTimes(1)
})
it('can discard a slow suggestion without modifying the installation', async () => {
  job = fixture('draft')
  await open()
  let respond
  api.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        respond = resolve
      }),
  )
  await click(de.installations.suggestion)
  await flushPromises()
  const signal = api.post.mock.calls[0][2].signal
  await page.get('[aria-label="' + de.installations.stopSuggestion + '"]').trigger('click')
  expect(signal.aborted).toBe(true)
  respond({ data: { runner: 'wine', role: 'game', program: { executable: 'setup.exe' } } })
  await flushPromises()
  expect(page.text()).not.toContain(de.installations.applySuggestion)
  expect(api.post).toHaveBeenCalledTimes(1)
})
it('requires per-player entitlement and an explicit seat limit for store titles', () => {
  const job = { ...fixture('review'), source: 'steam' }
  const shares = newSharing(job)
  expect(compatibleSharing(job, shares)).toBe(false)
  shares.players.push('one')
  expect(compatibleSharing(job, shares)).toBe(true)
  shares.seats = 0
  expect(compatibleSharing(job, shares)).toBe(false)
})
it('sends publication only after a deliberate confirmation of the reviewed revision', async () => {
  job = fixture('review')
  await open()
  await click('Freigeben')
  await flushPromises()
  expect(api.post).not.toHaveBeenCalled()
  expect(dialog).toBeTypeOf('function')
  await dialog()
  expect(api.post).toHaveBeenCalledExactlyOnceWith(
    base + '/build/actions',
    {
      action: 'publish',
      attempt: 'first',
      version: 7,
      confirmed: true,
      sharing: { seats: 0, players: [], requires_separate_installation: false },
    },
    expect.any(Object),
  )
})
it('does not silently retry a stale approval or forward command text from the UI', async () => {
  job = fixture('step_review')
  job.operation = {
    approval: 'digest',
    operation: {
      arguments: ['-x', 'two words'],
      purpose: '<script>blocked</script>',
      executable: 'package.exe',
      image: 'example/wine:stable',
      runner_pin: 'sha256:0123',
      expires: Math.floor(Date.now() / 1000) + 180,
    },
  }
  job.owns_session = true
  job.session = true
  await open()
  expect(page.text()).toContain('["-x","two words"]')
  expect(page.text()).toContain('sha256:0123')
  expect(page.find('script').exists()).toBe(false)
  await click('Befehl einmal erlauben')
  api.post.mockRejectedValueOnce({
    response: { data: { detail: 'approval_changed' }, status: 409 },
  })
  job = { ...fixture('manual'), version: 8 }
  await dialog()
  await flushPromises()
  expect(page.text()).toContain('abgelaufen')
  expect(api.post).toHaveBeenCalledExactlyOnceWith(
    base + '/build/actions',
    { action: 'approve_step', approval: 'digest', attempt: 'first', version: 7, confirmed: true },
    expect.any(Object),
  )
})
it('disables the one-time approval while the dialog is open when the grant expires', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  try {
    job = fixture('step_review')
    job.operation = {
      approval: 'one',
      operation: {
        executable: 'helper.exe',
        arguments: [],
        expires: Math.floor(Date.now() / 1000) + 2,
      },
    }
    await open(ReviewAction, { job })
    const approve = page.findAllComponents(QBtn).find((b) => b.text().includes('Befehl einmal'))
    expect(approve.props('disable')).toBe(false)
    await vi.advanceTimersByTimeAsync(2200)
    expect(approve.props('disable')).toBe(true)
    expect(page.text()).toContain('abgelaufen')
    expect(api.post).not.toHaveBeenCalled()
  } finally {
    vi.useRealTimers()
  }
})
it('displays the exact server-selected install drive and disables a missing destination', async () => {
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:fixture')
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  api.get.mockResolvedValueOnce({ data: new Blob(['fixture']) })
  job = fixture('input_review')
  job.plan.runner = 'proton'
  job.destination = 'I:\\'
  job.proposal = {
    action: { action: 'destination', risk: 'none' },
    approval: 'review',
    expires: Math.floor(Date.now() / 1000) + 180,
  }
  await open(ReviewAction, { job })
  expect(page.text()).toContain('Installationsziel I:\\ eingeben')
  await page.get('img').trigger('load')
  const approve = page.findAllComponents(QBtn).find((b) => b.text().includes('Eingabe einmal'))
  expect(approve.props('disable')).toBe(false)
  await page.setProps({ job: { ...job, destination: null } })
  expect(approve.props('disable')).toBe(true)
  expect(api.post).not.toHaveBeenCalled()
})

it('cannot approve input without an unchanged review frame', async () => {
  api.get.mockRejectedValueOnce({ response: { status: 409 } })
  job = fixture('input_review')
  job.proposal = {
    action: { action: 'click', purpose: 'next', x: 10, y: 15 },
    approval: 'review',
    expires: Math.floor(Date.now() / 1000) + 180,
  }
  await open(ReviewAction, { job })
  expect(page.text()).toContain('Bildschirm hat sich geändert')
  const approve = page.findAllComponents(QBtn).find((b) => b.text().includes('Eingabe einmal'))
  expect(approve.props('disable')).toBe(true)
  expect(page.find('img').exists()).toBe(false)
})
it('uses a fresh session ticket bound to the attempt without sending internal job data', async () => {
  await sessionTicket(fixture('manual'))
  expect(api.post).toHaveBeenCalledWith(base + '/build/session', { attempt: 'first', version: 7 })
})
it('keeps German and English installation labels aligned', () => {
  const same = (left, right) => {
    expect(Object.keys(left).sort()).toEqual(Object.keys(right).sort())
    for (const key of Object.keys(left))
      if (typeof left[key] === 'object') same(left[key], right[key])
  }
  same(de.installations, en.installations)
})

const protonRunner = {
  id: 'proton',
  image: 'local/linux:version',
  hosts: ['proton-host'],
  versions: ['11-20', '10-28'],
  default_version: '11-20',
}

it('uses the pinned version and a compatible host for GE-Proton', () => {
  const alternate = {
    ...options,
    hosts: [...options.hosts, { id: 'proton-host', name: 'GPU' }],
    runners: [protonRunner],
  }
  const form = newPlan(job, alternate)
  expect(form).toMatchObject({ runner: 'proton', host: 'proton-host', proton_version: '11-20' })
  expect(runnerName(form.runner, form.proton_version)).toBe('GE-Proton 11-20')
  expect(stageRequest(form).plan.proton_version).toBe('11-20')
  form.runner = 'wine'
  expect(stageRequest(form).plan).not.toHaveProperty('proton_version')
  const files = {
    programs: [
      ...volume.programs,
      { path: 'package.msi', kind: 'windows' },
      { path: 'app', kind: 'linux' },
    ],
  }
  expect(programs(files, 'proton')).toEqual(['setup.exe', 'bin/play.exe'])
  expect(programs(files, 'wine')).toContain('package.msi')
  expect(programs(files, 'linux')).toEqual(['app'])
})

it('offers only catalog Wine versions and resets review when switching them', async () => {
  const wine = {
    ...options.runners[1],
    versions: ['bundled', '11.16-staging'],
    default_version: 'bundled',
  }
  const catalog = { ...options, runners: [options.runners[0], wine] }
  api.get.mockImplementation(async (url) => ({ data: url.endsWith('/options') ? catalog : job }))
  await open()
  const select = (name) => page.findAllComponents(QSelect).find((c) => c.props('label') === name)
  const version = () => select(de.runner.STREAMARR_WINE_VERSION)
  expect(version().props('options')).toEqual(wine.versions)
  expect(version().props('displayValue')).toBe(de.runner.wineBundled)
  for (const box of page.findAllComponents(QCheckbox)) await box.trigger('click')
  await flushPromises()
  version().vm.$emit('update:modelValue', '11.16-staging')
  await flushPromises()
  expect(version().props('displayValue')).toBe('Wine Staging 11.16')
  expect(page.findAllComponents(QCheckbox).every((c) => !c.props('modelValue'))).toBe(true)
  const form = newPlan(job, catalog)
  expect(stageRequest(form).plan.wine_version).toBe('bundled')
  form.wine_version = '11.16-staging'
  expect(stageRequest(form).plan.wine_version).toBe('11.16-staging')
  expect(runnerName('wine', form.wine_version)).toBe('Wine Staging 11.16')
  select(de.installations.runner).vm.$emit('update:modelValue', 'linux')
  await flushPromises()
  expect(version()).toBeUndefined()
  expect(stageRequest({ ...form, runner: 'linux' }).plan).not.toHaveProperty('wine_version')
})

it('limits Proton to allowed hosts and resets consent after changing the version', async () => {
  const gpu = { id: 'proton-host', name: 'GPU' }
  api.get.mockImplementation(async (url) => ({
    data: url.endsWith('/options')
      ? {
          ...options,
          hosts: [...options.hosts, gpu],
          runners: [...options.runners, protonRunner],
        }
      : job,
  }))
  await open()
  const select = (name) =>
    page.findAllComponents(QSelect).find((c) => c.props('label') === de.installations[name])
  const stage = () => page.findAllComponents(QBtn).find((b) => b.text().includes('vorbereiten'))
  expect(select('protonVersion')).toBeUndefined()
  select('runner').vm.$emit('update:modelValue', 'proton')
  await flushPromises()
  expect(select('host').props('options')).toEqual([gpu])
  expect(select('host').props('modelValue')).toBe(gpu.id)
  expect(select('protonVersion').props('modelValue')).toBe('11-20')
  for (const box of page.findAllComponents(QCheckbox)) await box.trigger('click')
  await flushPromises()
  expect(stage().props('disable')).toBe(false)
  select('protonVersion').vm.$emit('update:modelValue', '10-28')
  await flushPromises()
  expect(stage().props('disable')).toBe(true)
  expect(page.findAllComponents(QCheckbox).every((c) => !c.props('modelValue'))).toBe(true)
  select('runner').vm.$emit('update:modelValue', 'wine')
  await flushPromises()
  expect(select('host').props('modelValue')).toBe('host')
  expect(select('protonVersion')).toBeUndefined()
  expect(api.post).not.toHaveBeenCalled()
})
