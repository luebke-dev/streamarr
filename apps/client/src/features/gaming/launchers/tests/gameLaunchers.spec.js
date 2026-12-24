import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import GameLaunchersSection from 'src/features/gaming/launchers/GameLaunchersSection.vue'
import GameRuntimesPage from 'src/features/admin/game-runtimes/GameRuntimesPage.vue'
import UserPermissionOverridesForm from 'src/features/admin/users/UserPermissionOverridesForm.vue'
import {
  getSectionComponent,
  getSectionTypeOptions,
} from 'src/features/library/sections/sectionRegistry'

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
const push = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
const auth = vi.hoisted(() => ({ isSuperuser: false, user: { guid: 'account' } }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('quasar', async (original) => ({ ...(await original()), useQuasar: () => ({ notify }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push, options: { history: {} } }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key, vars) => vars?.title || key }) }))
vi.mock('src/shared/utils/logger', () => ({ logger: { debug: vi.fn(), error: vi.fn() } }))

const steam = { title: 'Steam', guid: 'game-steam', launcher: 'steam', available: true }
const battle = { title: 'Battle.net', guid: 'game-battle', launcher: 'battlenet', available: true }

const steamProfile = {
  ...steam,
  name: 'steam',
  kind: 'steam',
  state_scope: 'user',
  runtime_profile: 'gow-app',
  docker_image: 'ghcr.io/luebke-dev/streamarr-game-steam:v1',
  inventory_repositories: ['streamarr-game-steam', 'streamarr-launcher-steam'],
  base_image: 'ghcr.io/games-on-whales/steam:edge',
  env: { STEAM_STARTUP_FLAGS: '-bigpicture steam://rungameid/{app_ref}' },
}
const battleProfile = {
  ...battle,
  name: 'battlenet',
  kind: 'lutris',
  state_scope: 'user',
  runtime_profile: 'gow-app',
  docker_image: 'ghcr.io/luebke-dev/streamarr-game-lutris:v1',
  inventory_repositories: ['streamarr-game-lutris', 'streamarr-launcher-battlenet'],
  base_image: 'ghcr.io/games-on-whales/lutris:edge',
  env: { LUTRIS_ARGS: 'lutris:battlenet', WOLF_LUTRIS_GAMEPAD_UI_ENABLE: '0' },
}

async function profileEditor(existing = []) {
  api.get.mockImplementation(async (uri) => ({
    data: uri.endsWith('/launcher-presets') ? [steamProfile, battleProfile] : existing,
  }))
  const view = mount(GameRuntimesPage, {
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

it('fills a blank profile from a store preset and never overwrites customized launch settings', async () => {
  const page = await profileEditor()
  const form = page.vm
  form.selectLauncher('steam')
  expect(form.collectEnv()).toEqual(steamProfile.env)
  form.selectLauncher('battlenet')
  expect(form.collectEnv()).toEqual(battleProfile.env)
  expect(form.form.docker_image).toBe(battleProfile.docker_image)
  form.form.state_scope = 'game'
  form.selectLauncher(null)
  expect(form.form.state_scope).toBe('game')
  expect(form.form.launcher).toBeNull()
  expect(form.collectEnv()).toEqual(battleProfile.env)
  form.selectLauncher('battlenet')
  api.post.mockResolvedValueOnce({ data: {} })
  await form.save()
  expect(api.post).toHaveBeenCalledWith('/api/game-runtimes', {
    name: 'battlenet',
    kind: 'lutris',
    env: battleProfile.env,
    launcher: 'battlenet',
    state_scope: 'game',
    docker_image: battleProfile.docker_image,
    runtime_profile: 'gow-app',
  })
  page.unmount()
})

it('reuses existing profiles explicitly and cloning cannot publish a duplicate card', async () => {
  const local = {
    ...steamProfile,
    guid: 'existing',
    is_builtin: true,
    launcher: null,
    docker_image: 'registry.example.org/custom:latest',
    env: { STEAM_STARTUP_FLAGS: '-bigpicture' },
  }
  const page = await profileEditor([local, battleProfile])
  const form = page.vm
  expect(form.launcherOptions.find((entry) => entry.value === 'battlenet').disable).toBe(true)
  form.selectLauncher('steam')
  expect(form.existingProfile.guid).toBe('existing')
  await form.save()
  expect(api.post).not.toHaveBeenCalled()
  form.reuseExisting()
  expect(api.put).not.toHaveBeenCalled()
  api.put.mockResolvedValueOnce({ data: {} })
  await form.save()
  expect(api.put).toHaveBeenCalledWith('/api/game-runtimes/existing', {
    kind: 'steam',
    env: local.env,
    launcher: 'steam',
    state_scope: 'user',
    docker_image: local.docker_image,
    runtime_profile: 'gow-app',
  })
  form.clone(battleProfile)
  expect(form.form.launcher).toBeNull()
  expect(form.form.name).toBe('')
  page.unmount()
})

it('can opt into the inventory image without touching the profile name, storage or custom environment', async () => {
  const page = await profileEditor()
  const form = page.vm
  form.selectLauncher('steam')
  const env = form.collectEnv()
  form.form.state_scope = 'game'
  form.form.name = 'my-profile'
  form.useLauncherImage(false)
  expect(form.form.docker_image).toBe(steamProfile.base_image)
  expect(form.hasScannerImage).toBe(false)
  form.useLauncherImage(true)
  expect(form.form.docker_image).toBe(steamProfile.docker_image)
  expect(form.hasScannerImage).toBe(true)
  expect(form.collectEnv()).toEqual(env)
  expect(form.form.name).toBe('my-profile')
  expect(form.form.state_scope).toBe('game')
  expect(api.put).not.toHaveBeenCalled()
  page.unmount()
})

it('explains the local build only for the matching preset and recognizes mirrored helpers', async () => {
  const page = await profileEditor()
  const form = page.vm
  form.selectLauncher('battlenet')
  expect(form.launcherBuildCommand).toBe('python3 images/launchers/build.py battlenet')
  form.form.docker_image = 'mirror/streamarr-game-lutris:pilot'
  expect(form.hasScannerImage).toBe(true)
  expect(form.launcherBuildCommand).toBe('')
  form.form.docker_image = 'mirror/streamarr-launcher-ubisoft-connect:v1'
  expect(form.hasScannerImage).toBe(false)
  form.form.docker_image = 'registry.example.org:5000/games/streamarr-launcher-battlenet:pilot'
  expect(form.hasScannerImage).toBe(true)
  expect(form.launcherBuildCommand).toBe('')
  form.form.docker_image = `mirror/streamarr-launcher-battlenet@sha256:${'a'.repeat(64)}`
  expect(form.hasScannerImage).toBe(true)
  form.form.runtime_profile = 'gow-steam'
  expect(form.hasScannerImage).toBe(false)
  form.form.runtime_profile = battleProfile.runtime_profile
  form.form.docker_image = steamProfile.docker_image
  expect(form.hasScannerImage).toBe(false)
  expect(form.launcherBuildCommand).toBe('')
  page.unmount()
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
  api.put.mockResolvedValue({ data: {} })
  const page = mount(UserPermissionOverridesForm, {
    props: { userGuid: 'other', ageRestricted: true },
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
  const grant = () => page.get('q-toggle-stub[label="launchers.allow"]')
  expect(grant().attributes('disable')).toBe('true')
  await page.setProps({ ageRestricted: false })
  expect(grant().attributes('disable')).toBe('false')
  page.vm.permOverrides.game_launchers_enabled = true
  await page.vm.savePermissionOverrides()
  expect(api.put).toHaveBeenCalledWith(url, { max_game_streams: 2, game_launchers_enabled: true })
  await page.setProps({ ageRestricted: true })
  expect(grant().attributes('disable')).toBe('false')
  await page.vm.resetPermissionOverrides()
  expect(api.put).toHaveBeenLastCalledWith(
    url,
    expect.objectContaining({ game_launchers_enabled: false }),
  )
  await page.setProps({ administrator: true })
  expect(page.find('q-toggle-stub[label="launchers.allow"]').exists()).toBe(false)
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

it('shows every launcher immediately and reuses the same cards to manage profiles', async () => {
  auth.isSuperuser = true
  api.get.mockResolvedValueOnce({ data: [steam, { ...battle, available: false }] })
  const row = view()
  await flushPromises()
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(row.findAll('[data-store]')).toHaveLength(2)
  await row.get('[data-store="battlenet"]').trigger('click')
  expect(push).toHaveBeenCalledWith({
    name: 'admin-game-profiles',
    state: { launcherPreset: 'battlenet' },
  })
  await row.vm.toggleManagement()
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(row.findAll('[data-store]')).toHaveLength(2)
  expect(row.get('[data-store="battlenet"]').classes()).toContain('setup-tile')
  await row.get('[data-store="battlenet"]').trigger('click')
  expect(push).toHaveBeenLastCalledWith({
    name: 'admin-game-profiles',
    state: { launcherPreset: 'battlenet' },
  })
  await row.get('[data-store="steam"]').trigger('click')
  expect(push).toHaveBeenLastCalledWith({
    name: 'admin-game-profiles',
    state: { launcherPreset: 'steam' },
  })
  expect(row.emitted('play-item')).toBeUndefined()
  expect(api.post).not.toHaveBeenCalled()
  await row.vm.toggleManagement()
  expect(row.findAll('[data-store]')).toHaveLength(2)
  row.unmount()
})

it('shows unavailable launchers without granting start or setup, even on a direct handler call', async () => {
  const unavailable = { ...battle, available: false }
  api.get.mockResolvedValueOnce({ data: [steam, unavailable] })
  const row = view()
  await flushPromises()
  expect(row.get('[data-store="battlenet"]').element.disabled).toBe(true)
  await row.vm.open(unavailable)
  expect(row.emitted('play-item')).toBeUndefined()
  expect(push).not.toHaveBeenCalled()
  expect(api.get).toHaveBeenCalledTimes(1)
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
  await row.vm.toggleManagement()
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

it('renders all launchers in one grid without requiring a second request or a management toggle', async () => {
  const games = Array.from({ length: 14 }, (_, i) => ({
    ...steam,
    guid: String(i),
    launcher: 'launcher-' + i,
    available: i < 3,
  }))
  api.get.mockResolvedValueOnce({ data: games })
  const row = view()
  await flushPromises()
  expect(row.get('.launcher-grid').findAll('[data-store]')).toHaveLength(14)
  expect(row.findAll('[data-store]:disabled')).toHaveLength(11)
  expect(api.get).toHaveBeenCalledTimes(1)
  row.unmount()
})
