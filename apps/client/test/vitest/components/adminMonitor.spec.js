import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import Monitor from 'src/pages/admin/SystemMonitorPage.vue'
import Tasks from 'src/pages/admin/TasksPage.vue'
import { getSystemMonitor, getRunningTasks } from 'src/services/systemAdminService'

vi.mock('src/services/systemAdminService', () => ({
  getSystemMonitor: vi.fn(),
  getRunningTasks: vi.fn(),
  getTasks: vi.fn(async () => []),
  getTaskHistory: vi.fn(async () => ({ items: [] })),
  runTask: vi.fn(),
  stopRunningTask: vi.fn(),
  getTaskRun: vi.fn(),
}))

function show(page) {
  const global = {
    plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
    renderStubDefaultSlot: true,
    stubs: Object.fromEntries(
      [
        'RouterLink',
        'QPage',
        'QIcon',
        'QBtn',
        'QSkeleton',
        'QLinearProgress',
        'QCard',
        'QCardSection',
        'QDialog',
        'QList',
        'QItem',
        'QItemSection',
        'QItemLabel',
        'QCardActions',
        'QTable',
        'QSelect',
        'QChip',
        'QTd',
        'AsyncState',
      ].map((key) => [key, true]),
    ),
    directives: { ClosePopup: {} },
  }
  return mount(page, { global })
}
it('shows GPU, history and service failures separately from unavailable checks', async () => {
  const sample = {
    at: 100,
    cpu: 75,
    ram_used: 1024,
    ram_total: 2048,
    gpus: [{ name: 'Card A', busy: 34, used: 512, total: 1024 }],
    storage: { cache: { used: 512, total: 1024 } },
  }
  getSystemMonitor.mockResolvedValue({
    at: 200,
    interval: 30,
    history: [{ ...sample, at: 80, cpu: 10 }, sample],
    checks: { worker: false, api: true },
    indexers: [{ name: 'Search', ok: null }],
    downloaders: [],
  })
  const wrapper = show(Monitor)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('75 %')
    expect(wrapper.text()).toContain('VRAM · Card A')
    expect(wrapper.text()).toContain('Nicht erreichbar')
    expect(wrapper.text()).toContain('Unbekannt')
    expect(wrapper.get('[role=alert]').text()).toContain('veraltet')
    expect(wrapper.get('path[stroke="currentColor"]').attributes('d')).toMatch(/^M.*L/)
  } finally {
    wrapper.unmount()
  }
})
it('can render before the first sample', async () => {
  getSystemMonitor.mockResolvedValue({ history: [], checks: { api: true } })
  const wrapper = show(Monitor)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('Noch keine Messwerte')
    expect(wrapper.text()).not.toContain('NaN')
  } finally {
    wrapper.unmount()
  }
})
it('shows a real work-unit count and offers stop only for cooperative jobs', async () => {
  getRunningTasks.mockResolvedValue([
    { task_id: 'scan', run_id: 'r1', elapsed: 8, done: 2, total: 5, cancellable: true },
    { task_id: 'probe', run_id: 'r2', elapsed: 7, cancellable: false },
  ])
  const wrapper = show(Tasks)
  try {
    await flushPromises()
    expect(wrapper.findAll('.live-row')).toHaveLength(2)
    expect(wrapper.text()).toContain('2 / 5')
    expect(wrapper.findAll('.live-row q-btn-stub')).toHaveLength(1)
  } finally {
    wrapper.unmount()
  }
})
