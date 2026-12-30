import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { QInput, QSelect, QToggle } from 'quasar'
import de from 'src/i18n/de-DE'
import LibrarySettingsPage from '../LibrarySettingsPage.vue'
import LibraryGeneral from '../LibraryGeneral.vue'
import GameOfferings from '../GameOfferings.vue'
import FavoriteOptimizationSettings from '../FavoriteOptimizationSettings.vue'
import FavoriteCleanupSettings from '../FavoriteCleanupSettings.vue'
import LibraryNaming from '../LibraryNaming.vue'

const svc = vi.hoisted(() => ({
  getLibrary: vi.fn(),
  getLibraryConfig: vi.fn(),
  saveLibraryConfig: vi.fn(),
  launcherPresets: vi.fn(),
  listRuntimes: vi.fn(),
  getFirmware: vi.fn(),
  getScoring: vi.fn(),
  getQualityLadder: vi.fn(),
  getQualityProfile: vi.fn(),
  saveQualityProfile: vi.fn(),
  previewNaming: vi.fn(),
  notify: vi.fn(),
  dialog: vi.fn(),
}))

vi.mock('../libraryAdminService', () => svc)
vi.mock('src/features/admin/game-runtimes/gameRuntimesService', () => svc)
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: svc.notify, dialog: svc.dialog }),
}))

function config(library) {
  const defaults = { folder: '{title}', file: '{title} ({year})' }
  const options = { replace_illegal_characters: true, colon_replacement: ' -' }
  return {
    enable_library: true,
    library_path: '/library/' + library,
    enable_on_demand_downloads: false,
    allowed_languages: ['de'],
    ...(library === 'games'
      ? {
          allowed_platforms: ['NES'],
          allowed_launchers: [],
          game_platforms: [
            { slug: 'nes', value: 'NES', label: 'NES' },
            { slug: 'pc', value: 'pc', label: 'PC' },
          ],
        }
      : {}),
    ...(['movies', 'shows'].includes(library)
      ? {
          favorite_optimization: {
            enabled: false,
            video_codec: 'hevc',
            max_resolution: 'original',
            minimum_savings: 15,
            audio_languages: [],
            subtitle_languages: [],
            subtitle_mode: 'all',
            restore_days: 14,
            upgrade_optimized: false,
          },
        }
      : {}),
    favorite_cleanup: { days: 0, include_manual: false, require_release: true },
    naming: { current: { ...defaults, ...options }, schema: { defaults, options, variables: [] } },
  }
}

let page, router
async function render(path) {
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/libraries/:id',
        component: LibrarySettingsPage,
        props: (route) => ({ libraryId: route.params.id }),
      },
      { path: '/other', component: { template: '<div />' } },
    ],
  })
  await router.push(path)
  page = mount(RouterView, {
    attachTo: document.body,
    global: {
      plugins: [router, createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: { QPage: { template: '<main><slot /></main>' } },
    },
  })
  await flushPromises()
}

async function go(section) {
  await router.replace({ query: { section } })
  await flushPromises()
}

function currentForm() {
  const forms = page.findAll('form').filter((form) => form.isVisible())
  expect(forms).toHaveLength(1)
  return forms[0]
}
async function submit() {
  await currentForm().trigger('submit')
  await flushPromises()
}

beforeEach(() => {
  vi.resetAllMocks()
  svc.getLibraryConfig.mockImplementation(async (type) => config(type))
  svc.saveLibraryConfig.mockImplementation(async (type, patch) => ({
    ...config(type),
    ...patch,
    naming: { ...config(type).naming, current: patch.naming ?? config(type).naming.current },
  }))
  svc.previewNaming.mockResolvedValue({ full_path: '/example' })
  svc.listRuntimes.mockResolvedValue([])
  svc.getFirmware.mockResolvedValue([])
  svc.launcherPresets.mockResolvedValue([{ launcher: 'steam', title: 'Steam', runner: 'linux' }])
})
afterEach(() => {
  page?.unmount()
})

it('keeps unsaved sections separate and never enables cleanup when saving a path or a file name', async () => {
  await render('/libraries/shows')
  expect(svc.getLibraryConfig).toHaveBeenCalledWith('shows')
  expect(svc.launcherPresets).not.toHaveBeenCalled()
  expect(svc.getScoring).not.toHaveBeenCalled()
  expect(svc.getQualityLadder).not.toHaveBeenCalled()
  expect(page.findComponent(LibraryNaming).exists()).toBe(false)
  const path = page.getComponent(LibraryGeneral).getComponent(QInput).get('input')
  await path.setValue('/library/../wrong')
  await submit()
  expect(svc.saveLibraryConfig).not.toHaveBeenCalled()
  await path.setValue('/shows')
  await go('cleanup')
  const cleanup = page.getComponent(FavoriteCleanupSettings)
  await cleanup.getComponent(QToggle).trigger('click')
  await cleanup.get('input[type=number]').setValue('21')
  await go('naming')
  expect(page.findAll('.section-dirty')).toHaveLength(2)
  const naming = page.getComponent(LibraryNaming)
  naming.getComponent(QInput).vm.$emit('update:modelValue', '{title} ({year})')
  await flushPromises()
  await submit()
  expect(svc.saveLibraryConfig).toHaveBeenLastCalledWith('shows', {
    naming: { ...config('shows').naming.current, folder: '{title} ({year})' },
  })
  await go('general')
  expect(path.element.value).toBe('/shows')
  await submit()
  expect(svc.saveLibraryConfig).toHaveBeenLastCalledWith('shows', { library_path: '/shows' })
  await go('cleanup')
  expect(cleanup.get('input[type=number]').element.value).toBe('21')
  await submit()
  expect(svc.saveLibraryConfig).toHaveBeenLastCalledWith('shows', {
    favorite_cleanup: { days: 21, include_manual: false, require_release: true },
  })
  expect(page.findAll('.section-dirty')).toHaveLength(0)
})

it('only loads platforms for games and sends an empty list when cleared', async () => {
  await render('/libraries/games?section=scoring')
  expect(svc.launcherPresets).not.toHaveBeenCalled()
  expect(svc.getScoring).not.toHaveBeenCalled()
  expect(page.get('[data-section]').attributes('data-section')).toBe('general')
  await go('offerings')
  expect(svc.launcherPresets).toHaveBeenCalledOnce()
  const section = page.getComponent(GameOfferings)
  expect(section.getComponent(QToggle).props('disable')).toBe(true)
  const input = section.getComponent(QSelect)
  expect(input.props('modelValue')).toEqual(['NES'])
  input.vm.$emit('update:modelValue', null)
  await flushPromises()
  await submit()
  expect(svc.saveLibraryConfig).toHaveBeenCalledWith('games', { allowed_platforms: [] })
  const store = page.getComponent(GameOfferings).getComponent(QToggle)
  expect(store.props('disable')).toBe(false)
  store.vm.$emit('update:modelValue', ['steam'])
  await flushPromises()
  await submit()
  expect(svc.saveLibraryConfig).toHaveBeenLastCalledWith('games', { allowed_launchers: ['steam'] })
})

it('keeps a failed save editable and asks before discarding a draft in another library', async () => {
  await render('/libraries/movies')
  const input = page.getComponent(LibraryGeneral).getComponent(QInput).get('input')
  await input.setValue('/new')
  svc.saveLibraryConfig.mockRejectedValueOnce(new Error('offline'))
  await submit()
  expect(svc.notify).toHaveBeenCalledWith(expect.objectContaining({ type: 'negative' }))
  expect(input.element.value).toBe('/new')
  svc.dialog.mockReturnValue({ onOk: () => ({ onDismiss: (resolve) => resolve() }) })
  await router.push('/libraries/books')
  expect(svc.dialog).toHaveBeenCalledOnce()
  expect(router.currentRoute.value.path).toBe('/libraries/movies')
  await currentForm().get('.form-actions .q-btn--flat').trigger('click')
  expect(input.element.value).toBe('/library/movies')
  await router.push('/libraries/books')
  await flushPromises()
  expect(page.getComponent(LibraryGeneral).getComponent(QInput).get('input').element.value).toBe(
    '/library/books',
  )
  expect(svc.dialog).toHaveBeenCalledOnce()
})

it('keeps a favorite draft until discarded, then shows the newly saved standard', async () => {
  let standard = {
    items: [{ id: 'hd', allowed: true }],
    cutoff: 'hd',
    upgrade_allowed: true,
    upgrade_delta: 1,
    usenet_delay: 0,
    torrent_delay: 0,
  }
  svc.getQualityLadder.mockResolvedValue([{ id: 'hd', label: 'HD' }])
  svc.getQualityProfile.mockImplementation(async () => structuredClone(standard))
  svc.saveQualityProfile.mockImplementation(async (_, values) => {
    standard = JSON.parse(JSON.stringify(values))
    return structuredClone(standard)
  })
  await render('/libraries/shows?section=quality')
  const select = async (index) => {
    await page.findAll('.profile-tabs button')[index].trigger('click')
    await flushPromises()
  }
  const toggle = () => currentForm().get('.switch-list .q-toggle')
  await select(1)
  await toggle().trigger('click')
  await select(0)
  await toggle().trigger('click')
  await submit()
  expect(svc.saveQualityProfile).toHaveBeenCalledWith(
    'shows',
    expect.objectContaining({ upgrade_allowed: false }),
    false,
  )
  await select(1)
  expect(svc.getQualityProfile).toHaveBeenCalledTimes(2)
  await currentForm().get('.has-changes .q-btn--flat').trigger('click')
  await flushPromises()
  expect(toggle().attributes('aria-checked')).toBe('false')
  expect(currentForm().find('.has-changes').exists()).toBe(false)
  expect(svc.saveQualityProfile).toHaveBeenCalledOnce()
})

it('ignores a late reply from the previous library', async () => {
  let finish
  svc.getLibraryConfig.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  await render('/libraries/movies')
  await router.push('/libraries/shows')
  await flushPromises()
  finish(config('movies'))
  await flushPromises()
  expect(page.getComponent(LibraryGeneral).getComponent(QInput).get('input').element.value).toBe(
    '/library/shows',
  )
})

it.each(['movies', 'shows'])(
  'saves only the storage policy and keeps direct upgrades optional for %s',
  async (type) => {
    await render('/libraries/' + type)
    await go('optimization')
    const panel = page.getComponent(FavoriteOptimizationSettings)
    expect(panel.findComponent(QInput).exists()).toBe(false)
    await panel.getComponent(QToggle).trigger('click')
    const [minimum, days] = panel.findAllComponents(QInput)
    await minimum.get('input').setValue('0')
    await submit()
    expect(svc.saveLibraryConfig).not.toHaveBeenCalled()
    await minimum.get('input').setValue('20')
    await days.get('input').setValue('7')
    await panel.findAllComponents(QToggle)[1].trigger('click')
    const [, , audio, subtitles] = panel.findAllComponents(QSelect)
    audio.vm.$emit('update:modelValue', ['de'])
    await flushPromises()
    subtitles.vm.$emit('update:modelValue', 'languages')
    await flushPromises()
    await submit()
    expect(svc.saveLibraryConfig).not.toHaveBeenCalled()
    panel.findAllComponents(QSelect)[4].vm.$emit('update:modelValue', ['en'])
    await flushPromises()
    await submit()
    expect(svc.saveLibraryConfig).toHaveBeenCalledWith(type, {
      favorite_optimization: {
        ...config(type).favorite_optimization,
        enabled: true,
        minimum_savings: 20,
        restore_days: 7,
        upgrade_optimized: true,
        audio_languages: ['de'],
        subtitle_mode: 'languages',
        subtitle_languages: ['en'],
      },
    })
  },
)

it('allows track-only changes and warns before removing forced subtitles', async () => {
  await render('/libraries/movies')
  await go('optimization')
  const panel = page.getComponent(FavoriteOptimizationSettings)
  await panel.getComponent(QToggle).trigger('click')
  panel.getComponent(QSelect).vm.$emit('update:modelValue', 'keep')
  await flushPromises()
  expect(panel.findAllComponents(QInput)).toHaveLength(1)
  expect(panel.findAllComponents(QToggle)).toHaveLength(1)
  panel.findAllComponents(QSelect)[3].vm.$emit('update:modelValue', 'none')
  await flushPromises()
  expect(panel.get('[role=status]').text()).toContain('erzwungene Untertitel')
  await submit()
  expect(svc.saveLibraryConfig).toHaveBeenCalledWith('movies', {
    favorite_optimization: {
      ...config('movies').favorite_optimization,
      enabled: true,
      video_codec: 'keep',
      subtitle_mode: 'none',
    },
  })
})

it('omits video settings on games', async () => {
  await render('/libraries/games')
  await go('optimization')
  expect(page.findComponent(FavoriteOptimizationSettings).exists()).toBe(false)
})

it.each(['movies', 'shows', 'music', 'games', 'books'])(
  'allows %s on-demand changes without sending other settings',
  async (kind) => {
    await render('/libraries/' + kind)
    const toggle = page
      .getComponent(LibraryGeneral)
      .findAllComponents(QToggle)
      .find(
        (control) => control.attributes('aria-label') === de.adminLibrary.enableOnDemandDownloads,
      )
    expect(toggle).toBeDefined()
    await toggle.trigger('click')
    await submit()
    expect(svc.saveLibraryConfig).toHaveBeenCalledExactlyOnceWith(kind, {
      enable_on_demand_downloads: true,
    })
  },
)
