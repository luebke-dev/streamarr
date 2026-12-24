import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { QExpansionItem, QItemSection, QItemLabel, QIcon, QSpinner } from 'quasar'
import GameSessionRow from 'src/features/admin/sessions/GameSessionRow.vue'
import { gameContainerStats } from 'src/features/gaming/sessions/coordinatorService'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/features/gaming/sessions/coordinatorService', () => ({ gameContainerStats: vi.fn() }))
it('loads runtime stats only on expansion and hides telemetry after disconnect', async () => {
  const game = {
    session_id: 'abc',
    user_name: 'Sam',
    title: 'AoE',
    runner_name: 'Studio',
    capture: 'Vulkan',
    devices: 2,
    stats: { sampled_at: 1700000000, fps: 60, loss: 0.4, ping: 8, mbps: 12, codec: 'AV1' },
  }
  gameContainerStats.mockResolvedValue({ cpu_percent: 5, gpu_percent: 0 })
  const wrapper = mount(GameSessionRow, {
    props: { game },
    global: { components: { QExpansionItem, QItemSection, QItemLabel, QIcon, QSpinner } },
  })
  expect(wrapper.text()).toContain('Sam')
  expect(wrapper.text()).toContain('Studio')
  expect(wrapper.text()).toContain('60 FPS')
  expect(gameContainerStats).not.toHaveBeenCalled()
  await wrapper.get('.q-item').trigger('click')
  await flushPromises()
  expect(gameContainerStats).toHaveBeenCalledWith('abc')
  expect(wrapper.text()).toContain('CPU 5.0 %')
  expect(wrapper.text()).not.toContain('adminDashboard.hostGpu')
  expect(wrapper.text()).toContain('adminDashboard.gameCapture Vulkan')
  expect(wrapper.text()).toContain('0.40 %')
  await wrapper.setProps({ game: { ...game, devices: 0 } })
  expect(wrapper.text()).toContain('common.parked')
  expect(wrapper.text()).not.toContain('60 FPS')
  wrapper.unmount()
})
