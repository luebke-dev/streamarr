import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import { QExpansionItem, QIcon, QLinearProgress, QBtn, QSkeleton } from 'quasar'
import Dashboard from 'src/features/admin/dashboard/DashboardPage.vue'
import { getStorageOverview } from 'src/features/admin/acquisition/acquisitionAdminService'
import de from 'src/i18n/de-DE'

vi.mock('src/features/admin/system/systemAdminService', () => ({
  getActivePlaybacks: async () => ({ sessions: [] }),
  getSystemMonitor: async () => ({
    at: 100,
    interval: 30,
    history: [
      {
        at: 100,
        cpu: 20,
        hosts: [
          {
            id: 'default',
            name: 'Lab',
            status: 'ok',
            cpu: 10,
            gpus: [{ id: 'a', name: 'Example GPU', busy: 33 }],
          },
        ],
      },
    ],
  }),
}))
vi.mock('src/features/gaming/sessions/coordinatorService', () => ({ gameContainerStats: vi.fn() }))
vi.mock('src/features/admin/acquisition/acquisitionAdminService', () => ({
  getDashboardSummary: async () => ({
    catalog: { MOVIES: 12345, SHOWS: 35, SONGS: 123456 },
    catalog_with_files: { MOVIES: 123, SHOWS: 21, SONGS: 0 },
    catalog_bytes: { MOVIES: 1024 ** 4, SHOWS: 1024 ** 3, OTHER: 1024 },
    indexed_bytes: { MOVIES: 1024 ** 4, EPISODES: 1024 ** 3, EXTRA: 1024 },
  }),
  getOnlineUsers: async () => ({ count: 0 }),
  listDownloads: async () => [],
  getDownloadOverview: async () => ({
    jobs: [
      { status: 'downloading', name: 'Active file', progress: 12 },
      { status: 'queued', name: 'Waiting file' },
    ],
  }),
  getStorageOverview: vi.fn(async () => ({ libraries: {}, downloads: {}, temp: {} })),
}))

it('shows counts and storage together and loads disk details only on demand', async () => {
  const wrapper = mount(Dashboard, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      components: {
        QExpansionItem,
        QIcon,
        QLinearProgress,
        QBtn,
        QSkeleton,
        RouterLink: RouterLinkStub,
      },
      stubs: { QPage: { template: '<main><slot /></main>' } },
    },
  })
  try {
    await flushPromises()
    expect(wrapper.text().match(/Aktive Wiedergaben/g)).toHaveLength(1)
    expect(wrapper.text().indexOf('Aktive Downloads')).toBeLessThan(
      wrapper.text().indexOf('Systemauslastung'),
    )
    expect(wrapper.text().match(/Aktive Downloads/g)).toHaveLength(1)
    expect(wrapper.text()).toContain('Active file')
    expect(wrapper.text()).not.toContain('Waiting file')
    expect(wrapper.text()).not.toContain('Warteschlange')
    expect(wrapper.text()).not.toContain('Letzte Downloads')
    const system = wrapper.get('[aria-labelledby="system-load"]')
    expect(system.text()).toContain('Systemauslastung')
    expect(system.text()).toContain('Example GPU')
    expect(system.text()).toContain('33 %')
    expect(wrapper.get('.playbacks').text()).not.toContain('Example GPU')
    const card = wrapper.get('aside section')
    expect(card.get('h2').text()).toBe('Medienkatalog')
    expect(card.findAll('.catalog-row.entry')).toHaveLength(6)
    expect(card.text()).not.toContain('Fotos')
    const shows = card
      .findAllComponents(RouterLinkStub)
      .find((row) => row.props('to') === '/admin/libraries/shows')
    expect(shows.text()).toContain('Serien')
    expect(shows.text()).toContain('21 von 35 mit Dateien')
    expect(shows.text()).toContain('1 GB')
    expect(card.findAll('.storage-bar span')).toHaveLength(3)
    expect(getStorageOverview).not.toHaveBeenCalled()
    await card.get('.q-expansion-item .q-item').trigger('click')
    await flushPromises()
    expect(getStorageOverview).toHaveBeenCalledOnce()
  } finally {
    wrapper.unmount()
  }
})
