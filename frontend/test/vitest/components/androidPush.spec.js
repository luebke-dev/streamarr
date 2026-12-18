import { mount } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { QItem, QItemSection, QItemLabel, QIcon, QToggle } from 'quasar'
import AndroidGamePush from 'src/components/user-settings/AndroidGamePush.vue'
import { setMediaPush, setGamePush } from 'src/services/gameSessions'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/services/gameSessions', () => ({
  mediaPushEnabled: false,
  gamePushEnabled: false,
  setMediaPush: vi.fn(),
  setGamePush: vi.fn(),
}))

it.each([true, false])('only toggles the chosen notification type (media=%s)', async (media) => {
  vi.clearAllMocks()
  const wrapper = mount(AndroidGamePush, {
    props: { media },
    global: { components: { QItem, QItemSection, QItemLabel, QIcon, QToggle } },
  })
  try {
    await wrapper.get('.q-toggle').trigger('click')
    expect(media ? setMediaPush : setGamePush).toHaveBeenCalledWith(true)
    expect(media ? setGamePush : setMediaPush).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})
