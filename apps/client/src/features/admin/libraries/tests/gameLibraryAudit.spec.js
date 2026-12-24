import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import {
  QBtn,
  QCard,
  QCardSection,
  QCheckbox,
  QExpansionItem,
  QIcon,
  QItem,
  QItemLabel,
  QItemSection,
  QLinearProgress,
  QList,
  QSeparator,
} from 'quasar'
import de from 'src/i18n/de-DE'
import GameLibraryAudit from 'src/features/admin/libraries/GameLibraryAudit.vue'
import { inspectGameLibrary } from 'src/features/admin/game-runtimes/gameRuntimesService'
vi.mock('src/features/admin/game-runtimes/gameRuntimesService', () => ({
  inspectGameLibrary: vi.fn(),
  getLastGameAudit: vi.fn().mockResolvedValue(null),
}))
it('only scans on request and presents platform and launch checks', async () => {
  inspectGameLibrary.mockResolvedValue({
    platforms: [{ key: 'nes', label: 'NES', count: 3, bytes: 1024, core: 'nestopia' }],
    issues: [{ key: 'missing', count: 1, examples: [{ title: 'Missing game', guid: '1' }] }],
    storage: [],
    unchecked_hashes: 0,
    incomplete: false,
  })
  const wrapper = mount(GameLibraryAudit, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      components: {
        QBtn,
        QCard,
        QCardSection,
        QCheckbox,
        QExpansionItem,
        QIcon,
        QItem,
        QItemLabel,
        QItemSection,
        QLinearProgress,
        QList,
        QSeparator,
        RouterLink: RouterLinkStub,
      },
    },
  })
  try {
    expect(inspectGameLibrary).not.toHaveBeenCalled()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(inspectGameLibrary).toHaveBeenCalledWith(false, expect.anything())
    expect(wrapper.text()).toContain('NES')
    expect(wrapper.text()).toContain('nestopia')
    expect(wrapper.text()).toContain('Datei am gespeicherten Ort nicht gefunden')
    expect(wrapper.text()).not.toContain('gameAudit.')
  } finally {
    wrapper.unmount()
  }
})
