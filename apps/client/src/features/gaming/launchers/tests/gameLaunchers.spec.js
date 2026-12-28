import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import GameLaunchersSection from 'src/features/gaming/launchers/GameLaunchersSection.vue'
import GameLibraryRuntimes from 'src/features/admin/game-runtimes/GameLibraryRuntimes.vue'
import UserPermissionOverridesForm from 'src/features/admin/users/UserPermissionOverridesForm.vue'
import {
  getSectionComponent,
  getSectionTypeOptions,
} from 'src/features/library/sections/sectionRegistry'

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
const push = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
const dialog = vi.hoisted(() =>
  vi.fn(() => ({
    onOk(callback) {
      callback()
      return this
    },
    onDismiss(callback) {
      callback()
      return this
    },
  })),
)
const auth = vi.hoisted(() => ({
  isSuperuser: false,
  user: { guid: 'account' },
  updateGamingPreferences: vi.fn(async () => ({})),
}))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify, dialog }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push, options: { history: {} } }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key, vars) => vars?.title || key }) }))
vi.mock('src/shared/utils/logger', () => ({ logger: { debug: vi.fn(), error: vi.fn() } }))

const steam = { title: 'Steam', guid: 'game-steam', launcher: 'steam', available: true }
const battle = { title: 'Battle.net', guid: 'game-battle', launcher: 'battlenet', available: true }

const wine = {
  guid: 'runner-wine',
  name: 'wine',
  kind: 'wine',
  runtime_profile: 'gow-app',
  state_scope: 'game',
  docker_image: 'ghcr.io/luebke-dev/streamarr-runner-wine:dev',
  is_builtin: true,
  env: { WINEESYNC: '1' },
}
const linux = { ...wine, guid: 'runner-linux', name: 'linux', kind: 'linux', env: {} }
const binding = {
  ...battle,
  kind: 'launcher',
  name: 'battlenet',
  state_scope: 'user',
  runtime_profile: 'gow-app',
  runner_guid: wine.guid,
  env: { GAME_ARGS: '--profile' },
  enabled: true,
}

async function profileEditor(existing = []) {
  api.get.mockImplementation(async (uri) => ({
    data: uri.endsWith('/launcher-presets')
      ? [
          { ...steam, runner: 'linux' },
          { ...battle, runner: 'wine' },
        ]
      : existing,
  }))
  const view = mount(GameLibraryRuntimes, {
    props: { section: 'runners' },
    global: {
      mocks: { $t: (key) => key },
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        QDialog: true,
        QTable: true,
        QSpinner: true,
        QBtn: true,
      },
    },
  })
  await flushPromises()
  view.vm.openCreate()
  return view
}

it('only offers compatible runners and keeps launcher updates free of images and commands', async () => {
  const view = await profileEditor([linux, wine, binding])
  const form = view.vm
  form.openEdit(binding)
  expect(form.compatible).toEqual([{ value: wine.guid, label: wine.name }])
  expect(form.runners).toHaveLength(2)
  expect(form.bindings).toEqual([binding])
  expect(form.inUse(wine)).toBe(true)
  expect(form.inUse(linux)).toBe(false)
  form.settings = { GAME_ARGS: '--new' }
  api.put.mockResolvedValue({ data: {} })
  await form.save()
  expect(api.put).toHaveBeenCalledWith('/api/game-runtimes/game-battle', {
    runner_guid: wine.guid,
    env: { GAME_ARGS: '--new' },
  })
  view.unmount()
})

it('clones only a runner and preserves custom variables', async () => {
  const view = await profileEditor([wine])
  const form = view.vm
  form.clone(wine)
  expect(form.form.name).toBe('')
  expect(form.binding).toBe(false)
  form.form.name = 'win-copy'
  api.post.mockResolvedValue({ data: {} })
  await form.save()
  expect(api.post).toHaveBeenCalledWith('/api/game-runtimes', {
    name: 'win-copy',
    kind: 'wine',
    runtime_profile: 'gow-app',
    state_scope: 'game',
    docker_image: wine.docker_image,
    env: wine.env,
    platforms: [],
    save_folders: [],
  })
  view.unmount()
})

it('keeps emulator targets independent of account launchers', async () => {
  const view = await profileEditor()
  const form = view.vm
  form.openEdit({
    ...wine,
    name: 'switch',
    kind: 'emulator',
    manifest: { id: 'switch', title: 'Ryujinx', platforms: ['switch'] },
  })
  expect(form.binding).toBe(false)
  expect(form.form.manifest.platforms).toEqual(['switch'])
  form.openCreate()
  expect(form.form.manifest.id).toBeUndefined()
  view.unmount()
})

function view(mediaType = 'GAMES') {
  return mount(GameLaunchersSection, {
    props: { section: {}, mediaType },
    global: {
      stubs: {
        QBtn: true,
        QSpinner: true,
        QIcon: true,
        QSkeleton: true,
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot/></div>' },
        QCard: false,
        QCardSection: false,
        QList: false,
        QItem: false,
      },
    },
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  auth.isSuperuser = false
})

it('allows a deliberate launcher grant and lets an admin revoke it even after setting an age limit', async () => {
  const url = '/api/users/other/permission-overrides'
  api.get.mockResolvedValueOnce({ data: { max_game_streams: 2, game_launchers_enabled: false } })
  api.put.mockImplementation(async (_url, changes) => ({
    data: { max_game_streams: 2, ...changes },
  }))
  const page = mount(UserPermissionOverridesForm, {
    props: { userGuid: 'other', groupRestrictsLaunchers: true },
    global: {
      mocks: { $t: (key) => key },
      stubs: {
        QForm: { template: '<form><slot /></form>' },
        QInput: true,
        QSelect: true,
        QToggle: true,
        LimitPeriodPair: true,
      },
    },
  })
  await flushPromises()
  expect(api.get).toHaveBeenCalledWith(url)
  const grant = () => page.get('q-select-stub[data-right="game_launchers_enabled"]')
  expect(grant().attributes('disable')).toBe('true')
  await page.setProps({ groupRestrictsLaunchers: false })
  expect(grant().attributes('disable')).toBe('false')
  page.vm.permOverrides.parental_max_age = 0
  await flushPromises()
  expect(grant().attributes('disable')).toBe('true')
  delete page.vm.permOverrides.parental_max_age
  page.vm.permOverrides.library_rules = { games: { block: ['blocked'] } }
  await flushPromises()
  expect(grant().attributes('disable')).toBe('true')
  delete page.vm.permOverrides.library_rules
  page.vm.permOverrides.game_launchers_enabled = true
  await page.vm.savePermissionOverrides()
  expect(api.put).toHaveBeenCalledWith(url, { game_launchers_enabled: true })
  await page.setProps({ groupRestrictsLaunchers: true })
  expect(grant().attributes('disable')).toBe('false')
  await page.vm.resetPermissionOverrides()
  expect(api.put).toHaveBeenLastCalledWith(
    url,
    expect.objectContaining({ game_launchers_enabled: null }),
  )
  await page.setProps({ administrator: true })
  expect(page.find('q-select-stub[data-right="game_launchers_enabled"]').exists()).toBe(false)
  page.unmount()
})

it('never saves empty grants after a failed permissions request', async () => {
  api.get.mockRejectedValueOnce(new Error('offline'))
  const page = mount(UserPermissionOverridesForm, {
    props: { userGuid: 'other' },
    global: { mocks: { $t: (key) => key } },
  })
  await flushPromises()
  expect(page.find('form').exists()).toBe(false)
  await page.vm.savePermissionOverrides()
  expect(api.put).not.toHaveBeenCalled()
  page.unmount()
})

it('offers a single launcher row in both Games editors including when the row is hidden', () => {
  const section = { section_type: 'game_launchers', is_enabled: false }
  const includesLaunchers = (layout) =>
    getSectionTypeOptions(undefined, layout).some((item) => item.value === section.section_type)
  expect(includesLaunchers({ mediaType: null })).toBe(false)
  expect(includesLaunchers({ mediaType: 'MUSIC' })).toBe(false)
  expect(includesLaunchers({ mediaType: 'GAMES' })).toBe(true)
  const games = { mediaType: 'GAMES', sections: [section] }
  expect(includesLaunchers(games)).toBe(false)
  expect(includesLaunchers({ ...games, section })).toBe(true)
})

it('links admins to the single Games library selector, including on an empty library', async () => {
  auth.isSuperuser = true
  api.get.mockResolvedValueOnce({ data: [] })
  const row = view()
  await flushPromises()
  expect(row.get('q-btn-stub').attributes('to')).toBe('/admin/libraries/games?section=offerings')
  expect(row.findAll('[data-store]')).toHaveLength(0)
  expect(api.get).toHaveBeenCalledTimes(1)
  row.unmount()
})

it('ignores unavailable launchers even on a direct handler call', async () => {
  const unavailable = { ...battle, available: false }
  api.get.mockResolvedValueOnce({ data: [steam, unavailable] })
  const row = view()
  await flushPromises()
  expect(row.find('[data-store="battlenet"]').exists()).toBe(false)
  await row.vm.open(unavailable)
  expect(row.emitted('play-item')).toBeUndefined()
  expect(push).not.toHaveBeenCalled()
  expect(api.get).toHaveBeenCalledTimes(1)
  row.unmount()
})

it('requires explicit consent before opening a launcher on the server', async () => {
  dialog.mockImplementationOnce(() => ({
    onOk() {
      return this
    },
    onDismiss(callback) {
      callback()
      return this
    },
  }))
  api.get.mockResolvedValueOnce({ data: [steam] }).mockResolvedValue({ data: [] })
  const row = view()
  await flushPromises()
  await row.get('[data-store="steam"]').trigger('click')
  await flushPromises()
  expect(dialog).toHaveBeenCalledWith(
    expect.objectContaining({ title: 'Steam', message: 'Steam', focus: 'cancel' }),
  )
  expect(row.emitted('play-item')).toBeUndefined()
  expect(push).not.toHaveBeenCalled()
  expect(auth.updateGamingPreferences).not.toHaveBeenCalled()
  expect(row.vm.opening).toBe('')
  row.unmount()
})

it('remembers confirmed launchers for this account across devices', async () => {
  api.get
    .mockResolvedValueOnce({ data: [{ ...steam, acknowledged: true }, { ...battle }] })
    .mockResolvedValue({ data: [] })
  const row = view()
  await flushPromises()
  await row.get('[data-store="steam"]').trigger('click')
  await flushPromises()
  expect(dialog).not.toHaveBeenCalled()
  for (let i = 0; i < 2; ++i) {
    await row.get('[data-store="battlenet"]').trigger('click')
    await flushPromises()
  }
  expect(row.emitted('play-item')).toHaveLength(3)
  expect(dialog).toHaveBeenCalledTimes(1)
  expect(auth.updateGamingPreferences).toHaveBeenCalledExactlyOnceWith({
    launcher_acknowledgements: ['battlenet'],
  })
  row.unmount()
})

it('uses the game id for direct games and the launcher id for store-only installations', async () => {
  const game = { title: 'Private Game', guid: 'private-steam', direct: true }
  const storeGame = { title: 'Open via store', guid: 'private-bnet', direct: false }
  api.get
    .mockResolvedValueOnce({
      data: [
        { ...steam, games: [game] },
        { ...battle, games: [storeGame] },
      ],
    })
    .mockResolvedValue({ data: [] })
  const row = view()
  await flushPromises()
  expect(row.vm.installations).toHaveLength(2)
  row.vm.showInstallations = true
  await flushPromises()
  expect(row.findAll('[data-installation]')).toHaveLength(2)
  await row.get('[data-installation="private-steam"]').trigger('click')
  await flushPromises()
  expect(row.emitted('play-item')[0][0]).toEqual({
    guid: game.guid,
    title: game.title,
    media_type: 'GAMES',
    launcher: 'steam',
  })
  await row.vm.playInstallation(storeGame, battle)
  expect(row.emitted('play-item')[1][0].guid).toBe(battle.guid)
  await row.setProps({ mediaType: 'BOOKS' })
  expect(row.vm.installations).toEqual([])
  row.unmount()
})

it('keeps stores out of Home, other libraries and unauthorized accounts', async () => {
  expect(getSectionComponent('game_launchers')).toBeTruthy()
  for (const type of [null, 'MOVIES', 'MUSIC'])
    expect(view(type).find('section').exists()).toBe(false)
  expect(api.get).not.toHaveBeenCalled()
  api.get.mockResolvedValueOnce({ data: [] })
  const row = view()
  await flushPromises()
  expect(row.find('section').exists()).toBe(false)
  expect(api.get).toHaveBeenCalledTimes(1)
})

it('uses the game player with no new session when resuming an existing store', async () => {
  api.get.mockResolvedValueOnce({ data: [steam, battle] })
  const row = view()
  await flushPromises()
  expect(api.get).toHaveBeenCalledWith('/api/coordinator/launchers')
  expect(row.get('[data-store="steam"]').attributes('data-couch-item')).toBe('launcher-steam')
  expect(row.get('[data-store="battlenet"] img').attributes('src')).toBe(
    '/icons/launchers/battlenet.svg',
  )
  api.get.mockResolvedValueOnce({
    data: [{ session_id: 'parked', media_id: steam.guid, devices: 0 }],
  })
  await row.get('[data-store="steam"]').trigger('click')
  await flushPromises()
  expect(push).toHaveBeenCalledWith({
    path: '/play/game-steam',
    query: { type: 'game', session: 'parked', mode: 'join' },
  })
  expect(row.emitted('play-item')).toBeUndefined()
  api.get.mockResolvedValueOnce({ data: [] })
  await row.get('[data-store="battlenet"]').trigger('click')
  await flushPromises()
  expect(row.emitted('play-item')).toEqual([
    [{ guid: battle.guid, title: battle.title, launcher: battle.launcher, media_type: 'GAMES' }],
  ])
  expect(notify).not.toHaveBeenCalled()
})

it('never creates a duplicate during a slow or failed session check', async () => {
  let finish
  api.get.mockResolvedValueOnce({ data: [steam] }).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  const row = view()
  await flushPromises()
  const card = row.get('[data-store="steam"]')
  await card.trigger('click')
  await card.trigger('click')
  expect(api.get).toHaveBeenCalledTimes(2)
  finish({ data: [{ session_id: 'full', media_id: steam.guid, devices: 2 }] })
  await flushPromises()
  expect(notify).toHaveBeenCalledWith({ type: 'warning', message: 'viewingHistory.twoDevices' })
  api.get.mockRejectedValueOnce(new Error('offline'))
  await card.trigger('click')
  await flushPromises()
  expect(row.emitted('play-item')).toBeUndefined()
  expect(push).not.toHaveBeenCalled()
})

it('discards late catalog replies when navigating to another library', async () => {
  let finish
  api.get.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  const row = view()
  await row.setProps({ mediaType: 'BOOKS' })
  finish({ data: [steam] })
  await flushPromises()
  expect(row.find('section').exists()).toBe(false)
})

it('refreshes post-installation state on return and forgets it on loss of access', async () => {
  api.get.mockResolvedValueOnce({ data: [steam] })
  const row = view()
  await flushPromises()
  expect(row.vm.installations).toHaveLength(0)
  api.get.mockResolvedValueOnce({
    data: [{ ...steam, games: [{ title: 'Game', guid: 'test', direct: true }] }],
  })
  row.vm.refresh()
  await flushPromises()
  expect(row.vm.installations).toHaveLength(1)
  row.vm.showInstallations = true
  api.get.mockResolvedValueOnce({ data: [] })
  row.vm.refresh()
  await flushPromises()
  expect(row.vm.installations).toEqual([])
  expect(row.vm.showInstallations).toBe(false)
  expect(row.find('section').exists()).toBe(false)
  row.unmount()
})

it('does not resume a launcher after leaving the games page', async () => {
  for (const leaving of ['switch', 'unmount']) {
    let finish
    api.get.mockResolvedValueOnce({ data: [steam] }).mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    const row = view()
    await flushPromises()
    await row.get('[data-store="steam"]').trigger('click')
    if (leaving === 'switch') await row.setProps({ mediaType: 'BOOKS' })
    else row.unmount()
    finish({ data: [{ session_id: 'parked', media_id: steam.guid, devices: 0 }] })
    await flushPromises()
    expect(push).not.toHaveBeenCalled()
    expect(row.emitted('play-item')).toBeUndefined()
  }
})

it('renders only the launchers offered by the server, in a single request', async () => {
  const games = Array.from({ length: 10 }, (_, i) => ({
    ...steam,
    guid: String(i),
    launcher: 'launcher-' + i,
    available: i < 3,
  }))
  api.get.mockResolvedValueOnce({ data: games })
  const row = view()
  await flushPromises()
  expect(row.get('.launcher-grid').findAll('[data-store]')).toHaveLength(3)
  expect(row.findAll('[data-store]:disabled')).toHaveLength(0)
  expect(api.get).toHaveBeenCalledTimes(1)
  row.unmount()
})

it('lets admins toggle a runner without clearing its store selection', async () => {
  const view = await profileEditor([linux, { ...wine, enabled: false }, binding])
  const editor = view.vm
  expect(editor.stores.find((store) => store.launcher === 'battlenet')).toMatchObject({
    disabled: true,
    row: { enabled: true },
  })
  api.put.mockResolvedValueOnce({ data: { ...wine, enabled: true } })
  await editor.setEnabled(wine, true)
  expect(api.put).toHaveBeenCalledWith('/api/game-runtimes/runner-wine', { enabled: true })
  view.unmount()
})

it('only sends relative save folder declarations for a custom per-game home', async () => {
  const view = await profileEditor([linux])
  const editor = view.vm
  editor.clone({ ...linux, manifest: { platforms: ['pc'], save_folders: ['saves'] } })
  Object.assign(editor.form, { name: 'local', savePaths: ' data/saves  \n\nSaved Games' })
  api.post.mockResolvedValue({ data: { guid: 'added' } })
  await editor.save()
  expect(api.post).toHaveBeenLastCalledWith(
    '/api/game-runtimes',
    expect.objectContaining({
      name: 'local',
      platforms: ['pc'],
      save_folders: ['data/saves', 'Saved Games'],
    }),
  )
  editor.form.state_scope = 'user'
  await editor.save()
  expect(api.post).toHaveBeenLastCalledWith(
    '/api/game-runtimes',
    expect.objectContaining({
      state_scope: 'user',
      save_folders: [],
    }),
  )
  view.unmount()
})
