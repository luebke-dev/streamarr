import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import { Dialog, Notify } from 'quasar'
import de from 'src/i18n/de-DE'
import Monitor from 'src/features/admin/system/SystemMonitorPage.vue'
import SystemResources from 'src/features/admin/dashboard/SystemResources.vue'
import { resourceGroups } from 'src/features/admin/dashboard/systemResources'
import Tasks from 'src/features/admin/system/TasksPage.vue'
import {
  getSystemMonitor,
  getRunningTasks,
  getTasks,
  getTaskHistory,
  runTask,
} from 'src/features/admin/system/systemAdminService'

vi.mock('quasar', async (real) => ({
  ...(await real()),
  Dialog: { create: vi.fn() },
  Notify: { create: vi.fn() },
}))
vi.mock('src/features/admin/system/systemAdminService', () => ({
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
        'QTab',
        'QTabs',
        'QInput',
        'QTooltip',
        'QTd',
        'AsyncState',
      ].map((key) => [key, true]),
    ),
    directives: { ClosePopup: {} },
  }
  return mount(page, { global })
}
it('keeps runners and identically named GPUs separate across reordering and outages', () => {
  const card = (id, busy) => ({ id, name: 'Card', busy })
  const node = (id, ...gpus) => ({ id, name: 'Lab', status: 'ok', gpus })
  const first = node('a', card('01', 10), card('02', 20))
  const second = node('b', card('01', 80))
  const down = { ...first, status: 'unavailable', gpus: [] }
  const history = [
    { hosts: [first, second] },
    { hosts: [second, down] },
    { hosts: [second, node('a', card('02', 25), card('01', 0))] },
  ]
  const [, b, a] = resourceGroups(history, (key) => key)
  expect(a.rows[1].metrics[0].values).toEqual([20, undefined, 25])
  expect(a.rows[2].metrics[0].values).toEqual([10, undefined, 0])
  expect(a.rows[1].name).not.toEqual(a.rows[2].name)
  expect(b.rows[1].metrics[0].values).toEqual([80, 80, 80])
  expect(resourceGroups(history.slice(0, 2), (key) => key)[2].rows[1].metrics[0].value).toBe('–')
})
it('hides stale dashboard readings and distinguishes zero, missing and GPU-only hosts', async () => {
  const view = show(SystemResources)
  const point = {
    at: 100,
    tx_bps: 0,
    cpu: 8,
    hosts: [
      { id: 'a', name: 'Rack A', status: 'gpu_only', gpus: [{ name: 'Card A', busy: 0 }] },
      { id: 'b', name: 'Rack B', status: 'unavailable', gpus: [] },
    ],
  }
  const snapshot = { at: 120, interval: 30, history: [point] }
  try {
    await view.setProps({ snapshot })
    const [api, legacy, offline] = view.findAll('.node')
    expect(api.text()).toContain('0 B/s')
    expect(legacy.text()).toContain('Nur GPU-Daten')
    expect(legacy.text()).toContain('0 %')
    expect(legacy.text()).not.toContain('CPU')
    expect(offline.text()).toContain('Messwerte nicht verfügbar')
    expect(offline.find('progress').exists()).toBe(false)
    await view.setProps({ snapshot: { ...snapshot, at: 191 } })
    expect(view.text()).toContain('veraltet')
    expect(view.find('.node').exists()).toBe(false)
    await view.setProps({ snapshot: { ...snapshot, history: [] } })
    expect(view.text()).toContain('Noch keine Messwerte')
  } finally {
    view.unmount()
  }
})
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
    expect(wrapper.get('.check').text()).toContain('Worker')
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
it('shows a localized scan in the task list and history, including a busy scan', async () => {
  const id = 'scan_media_libraries'
  getTasks.mockResolvedValueOnce([{ id, category: 'library', name: 'Scan Media Libraries' }])
  getRunningTasks.mockResolvedValueOnce([])
  getTaskHistory.mockResolvedValueOnce({
    items: [
      {
        event_type: 'task.failed',
        message: 'Failed worker task scan_media_libraries',
        extra_data: JSON.stringify({
          task_id: id,
          error: 'library_scan_already_running',
          status: 'failed',
        }),
      },
    ],
  })
  const wrapper = show(Tasks)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('Bibliotheken durchsuchen')
    expect(wrapper.text()).not.toContain('Scan Media Libraries')
    expect(getTaskHistory).not.toHaveBeenCalled()
    wrapper.vm.tab = 'history'
    await flushPromises()
    const [row] = wrapper.vm.historyRows
    expect(row.message).toBe('Bibliotheken durchsuchen')
    expect(row.statusLabel).toBe('Fehlgeschlagen')
    expect(row.error).toContain('Ein anderer Scan läuft bereits')
    expect(row.task.id).toBe(id)
  } finally {
    wrapper.unmount()
  }
})
it('requires explicit confirmation on both first run and retry of invitation cleanup', async () => {
  const task = { id: 'cleanup_expired_invites', category: 'cleanup' }
  getTasks.mockResolvedValueOnce([task])
  getRunningTasks.mockResolvedValue([])
  getTaskHistory.mockResolvedValueOnce({
    items: [
      {
        guid: 'failed',
        event_type: 'task.failed',
        extra_data: JSON.stringify({ task_id: task.id, status: 'failed', run_id: 'previous' }),
      },
    ],
  })
  const onOk = vi.fn()
  vi.spyOn(Dialog, 'create').mockReturnValue({ onOk })
  vi.spyOn(Notify, 'create').mockReturnValue(vi.fn())
  const wrapper = show(Tasks)
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('Abgelaufene Einladungen bereinigen')
    await wrapper.get('[aria-label^="Starten"]').trigger('click')
    expect(Dialog.create).toHaveBeenCalledWith(expect.objectContaining({ focus: 'cancel' }))
    expect(runTask).not.toHaveBeenCalled()
    wrapper.vm.tab = 'history'
    await flushPromises()
    expect(wrapper.find('q-table-stub').exists()).toBe(false)
    await wrapper.get('[aria-label^="Erneut starten"]').trigger('click')
    expect(onOk).toHaveBeenCalledTimes(2)
    expect(runTask).not.toHaveBeenCalled()
    await onOk.mock.calls[1][0]()
    expect(runTask).toHaveBeenCalledExactlyOnceWith(task.id)
  } finally {
    wrapper.unmount()
    vi.restoreAllMocks()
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

it('filters charts with a single runner and distinguishes missing storage data from empty disks', async () => {
  getSystemMonitor.mockResolvedValue({
    at: 100,
    interval: 15,
    history: [
      {
        at: 100,
        cpu: 1,
        hosts: [{ id: 'one', name: 'Rack A', cpu: 34, status: 'ok' }],
        storage: { cache: { used: 0, total: 10 }, downloads: { used: 0, total: 0 } },
      },
    ],
  })
  const wrapper = show(Monitor)
  try {
    await flushPromises()
    expect(wrapper.findAll('.disk')[0].text()).toContain('0 %')
    expect(wrapper.findAll('.disk')[1].text()).toContain('–')
    expect(wrapper.findAll('.disk')[1].text()).not.toContain('0 %')
    expect(wrapper.text()).toContain('Streamarr API')
    wrapper.getComponent({ name: 'QSelect' }).vm.$emit('update:modelValue', 'one')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Streamarr API')
    expect(wrapper.text()).toContain('34 %')
  } finally {
    wrapper.unmount()
  }
})
