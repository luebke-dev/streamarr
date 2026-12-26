import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import GameVersionSelect from '../GameVersionSelect.vue'
import { getGamePlatforms, selectGameRom } from '../coordinatorService'
import { mergeSearchHits } from 'src/features/search/mergeSearchHits'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('../coordinatorService', () => ({ getGamePlatforms: vi.fn(), selectGameRom: vi.fn() }))

const editions = [
  { guid: 'new', title: 'Storm Plus', installed: true },
  { guid: 'old', title: 'Storm', installed: false },
]

function mountPicker(props) {
  return mount(GameVersionSelect, {
    props,
    global: {
      stubs: {
        QSelect: {
          name: 'QSelect',
          props: ['modelValue', 'label', 'options'],
          emits: ['update:modelValue'],
          template: '<div />',
        },
        QBtn: true,
        QItem: true,
        QIcon: true,
        QItemSection: true,
        QItemLabel: true,
      },
    },
  })
}

beforeEach(() => vi.resetAllMocks())

it('keeps edition choice independent of an installed ROM selection', async () => {
  getGamePlatforms.mockResolvedValue([
    {
      label: 'Console',
      roms: [
        { file_guid: 'us', name: 'Storm Plus (USA).rom' },
        { file_guid: 'eu', name: 'Storm Plus (Europe).rom', selected: true },
      ],
    },
  ])
  const view = mountPicker({ gameId: 'new', editions, installed: true })
  await flushPromises()
  const [version, rom] = view.findAllComponents({ name: 'QSelect' })
  expect(version.props('modelValue')).toBe('new')
  expect(rom.props('modelValue')).toBe('eu')
  version.vm.$emit('update:modelValue', 'no-access')
  expect(view.emitted('edition')).toBeUndefined()
  version.vm.$emit('update:modelValue', 'old')
  expect(view.emitted('edition')).toEqual([['old']])
  expect(selectGameRom).not.toHaveBeenCalled()
  rom.vm.$emit('update:modelValue', 'us')
  await flushPromises()
  expect(selectGameRom).toHaveBeenCalledWith('new', 'us')
  view.unmount()
})

it('does not request ROMs for a download-only game and skips single editions', async () => {
  const view = mountPicker({ gameId: 'old', editions })
  expect(view.findAllComponents({ name: 'QSelect' })).toHaveLength(1)
  await view.setProps({ editions: editions.slice(1) })
  expect(view.findAllComponents({ name: 'QSelect' })).toHaveLength(0)
  expect(getGamePlatforms).not.toHaveBeenCalled()
  view.unmount()
})

it('folds an IGDB preview into its playable edition without absorbing a sequel', () => {
  const root = { type: 'games', igdb_id: 46, igdb_group: '46' }
  const child = { type: 'games', igdb_id: 52, igdb_group: '46', in_library: true, id: 'local' }
  const sequel = { type: 'games', igdb_id: 53, igdb_group: '53' }
  expect(mergeSearchHits([root], [child, sequel])).toEqual([child, sequel])
})
